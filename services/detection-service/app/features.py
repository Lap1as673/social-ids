"""Нормализация входа CICFlowMeter для detection-service.

CICFlowMeter (live-трафик) и CIC-IDS2018 (обучающий датасет) называют
одни и те же признаки по-разному. Модель ждёт канонические имена из
``feature_cols.txt``, поэтому перед предсказанием входной словарь нужно
нормализовать. Здесь же извлекаются IP-адреса источника и назначения
для записи в таблицу ``alerts``.

Пример:
    >>> normalize_flow({"Total Fwd Packet": 8}, ["Tot Fwd Pkts"])
    {'Tot Fwd Pkts': 8.0}
"""

from __future__ import annotations

import ipaddress
import math
from collections.abc import Mapping, Sequence
from typing import Any

# Каноническое имя (как в feature_cols.txt) -> альтернативные имена.
# Для признаков, которые совпадают, достаточно пустого кортежа:
# каноническое имя всегда добавляется автоматически.
FEATURE_ALIASES: dict[str, tuple[str, ...]] = {
    "Flow Duration": (),
    "Tot Fwd Pkts": ("Total Fwd Packet", "Total Fwd Packets"),
    "Tot Bwd Pkts": ("Total Bwd packets", "Total Bwd Packets"),
    "TotLen Fwd Pkts": ("Total Length of Fwd Packet", "Total Length of Fwd Packets"),
    "TotLen Bwd Pkts": ("Total Length of Bwd Packet", "Total Length of Bwd Packets"),
    "Fwd Pkt Len Max": ("Fwd Packet Length Max",),
    "Fwd Pkt Len Min": ("Fwd Packet Length Min",),
    "Fwd Pkt Len Mean": ("Fwd Packet Length Mean",),
    "Fwd Pkt Len Std": ("Fwd Packet Length Std",),
    "Bwd Pkt Len Max": ("Bwd Packet Length Max",),
    "Bwd Pkt Len Min": ("Bwd Packet Length Min",),
    "Bwd Pkt Len Mean": ("Bwd Packet Length Mean",),
    "Bwd Pkt Len Std": ("Bwd Packet Length Std",),
    "Pkt Len Min": ("Packet Length Min",),
    "Pkt Len Max": ("Packet Length Max",),
    "Pkt Len Mean": ("Packet Length Mean",),
    "Pkt Len Std": ("Packet Length Std",),
    "Pkt Size Avg": ("Average Packet Size", "Packet Size Avg"),
    "Fwd Seg Size Avg": ("Fwd Segment Size Avg", "Avg Fwd Segment Size"),
    "Bwd Seg Size Avg": ("Bwd Segment Size Avg", "Avg Bwd Segment Size"),
    "Fwd Header Len": ("Fwd Header Length",),
    "Bwd Header Len": ("Bwd Header Length",),
    "Down/Up Ratio": (),
    "Fwd Act Data Pkts": ("Fwd Act Data Packets",),
}

# Каноническое имя -> альтернативные имена IP-адресов.
ENDPOINT_ALIASES: dict[str, tuple[str, ...]] = {
    "src_ip": ("Src IP", "Source IP", "Source Address"),
    "dst_ip": ("Dst IP", "Destination IP", "Destination Address"),
}


def _normalize_name(name: Any) -> str:
    """Убирает лишние пробелы и приводит имя к нижнему регистру."""
    return " ".join(str(name).strip().split()).casefold()


def _build_alias_map(feature_cols: Sequence[str]) -> dict[str, str]:
    """Строит отображение ``нормализованное имя -> каноническое имя``."""
    alias_map: dict[str, str] = {}
    for canonical in feature_cols:
        aliases = (canonical, *FEATURE_ALIASES.get(canonical, ()))
        for alias in aliases:
            alias_map[_normalize_name(alias)] = canonical
    return alias_map


def _to_float(value: Any) -> float:
    """Безопасно приводит значение к float, заменяя мусор/NaN/inf на 0."""
    if value is None:
        return 0.0

    if isinstance(value, str):
        value = value.strip()
        if not value:
            return 0.0

    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0

    return result if math.isfinite(result) else 0.0


def normalize_flow(data: Mapping[str, Any], feature_cols: Sequence[str]) -> dict[str, float]:
    """Возвращает словарь с каноническими именами признаков модели.

    Неизвестные поля игнорируются, отсутствующие признаки заполняются нулями.
    Имена сравниваются без учёта регистра и лишних пробелов, поэтому
    ``"  total fwd packet  "`` и ``"Total Fwd Packet"`` считаются одним и тем же.
    """
    alias_map = _build_alias_map(feature_cols)
    normalized = {feature: 0.0 for feature in feature_cols}

    for key, value in data.items():
        canonical = alias_map.get(_normalize_name(key))
        if canonical is not None:
            normalized[canonical] = _to_float(value)

    return normalized


def _normalize_ip(value: Any) -> str | None:
    """Проверяет и нормализует IP-адрес. Возвращает ``None`` для мусора."""
    if value is None:
        return None

    text = str(value).strip()
    if not text or text.casefold() in {"nan", "none", "unknown", "null"}:
        return None

    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def extract_endpoints(data: Mapping[str, Any]) -> dict[str, str]:
    """Извлекает IP-адреса источника и назначения из строки потока.

    Поддерживает как имена CICFlowMeter (``Src IP``/``Dst IP``), так и
    канонические (``src_ip``/``dst_ip``). Если адрес отсутствует или
    некорректен, возвращается ``"unknown"``.
    """
    alias_map: dict[str, str] = {}
    for canonical, aliases in ENDPOINT_ALIASES.items():
        for alias in (canonical, *aliases):
            alias_map[_normalize_name(alias)] = canonical

    endpoints = {"src_ip": "unknown", "dst_ip": "unknown"}

    for key, value in data.items():
        canonical = alias_map.get(_normalize_name(key))
        if canonical is None:
            continue

        normalized_ip = _normalize_ip(value)
        if normalized_ip is not None:
            endpoints[canonical] = normalized_ip

    return endpoints
