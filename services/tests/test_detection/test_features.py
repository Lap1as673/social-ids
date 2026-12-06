"""Тесты нормализации признаков CICFlowMeter -> CIC-IDS2018."""

from __future__ import annotations

import csv
import ipaddress
from pathlib import Path

import pytest

from app.features import FEATURE_ALIASES, extract_endpoints, normalize_flow

PROJECT_ROOT = Path(__file__).resolve().parents[3]
FEATURE_COLS_FILE = PROJECT_ROOT / "services" / "ml" / "models" / "feature_cols.txt"
SAMPLE_FLOW_CSV = (
    PROJECT_ROOT / "services" / "cicflowmeter" / "output" / "traffic.pcap_Flow.csv"
)


def load_feature_cols() -> list[str]:
    return [
        line.strip()
        for line in FEATURE_COLS_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_aliases_cover_all_model_features():
    """Для каждого признака модели должно быть известно его CICFlowMeter-имя."""
    assert set(load_feature_cols()) == set(FEATURE_ALIASES)


def test_every_feature_is_mapped_from_its_alias():
    """Каждый канонический признак должен находиться по своему альтернативному имени."""
    feature_cols = load_feature_cols()
    row: dict[str, int] = {}
    expected: dict[str, float] = {}

    for index, canonical in enumerate(feature_cols, start=1):
        aliases = FEATURE_ALIASES[canonical]
        source_name = aliases[0] if aliases else canonical
        row[source_name] = index
        expected[canonical] = float(index)

    assert normalize_flow(row, feature_cols) == expected


def test_names_are_normalized_by_case_and_whitespace():
    feature_cols = load_feature_cols()
    normalized = normalize_flow({"  total fwd packet  ": 42}, feature_cols)
    assert normalized["Tot Fwd Pkts"] == 42.0


def test_invalid_values_become_zero():
    feature_cols = load_feature_cols()
    normalized = normalize_flow(
        {
            "Flow Duration": None,
            "Total Fwd Packet": "nan",
            "Total Bwd packets": "inf",
            "Total Length of Fwd Packet": "not-a-number",
        },
        feature_cols,
    )

    assert normalized["Flow Duration"] == 0.0
    assert normalized["Tot Fwd Pkts"] == 0.0
    assert normalized["Tot Bwd Pkts"] == 0.0
    assert normalized["TotLen Fwd Pkts"] == 0.0


def test_extract_endpoints_from_cicflowmeter_names():
    assert extract_endpoints(
        {"Src IP": "62.178.10.164", "Dst IP": "96.233.0.0"}
    ) == {
        "src_ip": "62.178.10.164",
        "dst_ip": "96.233.0.0",
    }


def test_extract_endpoints_from_canonical_names():
    assert extract_endpoints(
        {"src_ip": "10.0.0.1", "dst_ip": "10.0.0.2"}
    ) == {
        "src_ip": "10.0.0.1",
        "dst_ip": "10.0.0.2",
    }


def test_extract_endpoints_normalizes_case_whitespace_and_ipv6():
    assert extract_endpoints(
        {
            "  src ip  ": " 10.0.0.1 ",
            " DST IP ": "2001:0db8:0000:0000:0000:0000:0000:0001",
        }
    ) == {
        "src_ip": "10.0.0.1",
        "dst_ip": "2001:db8::1",
    }


def test_extract_endpoints_falls_back_to_unknown():
    assert extract_endpoints({}) == {"src_ip": "unknown", "dst_ip": "unknown"}
    assert extract_endpoints(
        {"Src IP": "not-an-ip", "Dst IP": None}
    ) == {
        "src_ip": "unknown",
        "dst_ip": "unknown",
    }
    assert extract_endpoints(
        {"Src IP": "nan", "Dst IP": ""}
    ) == {
        "src_ip": "unknown",
        "dst_ip": "unknown",
    }


@pytest.mark.skipif(
    not SAMPLE_FLOW_CSV.exists(),
    reason="нет примера CSV от CICFlowMeter",
)
def test_real_cicflowmeter_row_is_mapped():
    """Строка из реального CICFlowMeter-файла не должна терять признаки."""
    feature_cols = load_feature_cols()
    with SAMPLE_FLOW_CSV.open(newline="", encoding="utf-8") as f:
        row = next(csv.DictReader(f))

    normalized = normalize_flow(row, feature_cols)

    # Эти признаки есть только под именами CICFlowMeter — раньше они терялись.
    assert normalized["Flow Duration"] == float(row["Flow Duration"])
    assert normalized["Tot Fwd Pkts"] == float(row["Total Fwd Packet"])
    assert normalized["TotLen Fwd Pkts"] == float(row["Total Length of Fwd Packet"])
    assert normalized["Pkt Len Min"] == float(row["Packet Length Min"])
    assert normalized["Pkt Size Avg"] == float(row["Average Packet Size"])
    assert normalized["Fwd Header Len"] == float(row["Fwd Header Length"])

    # IP-адреса тоже должны извлекаться из CICFlowMeter-имён.
    assert extract_endpoints(row) == {
        "src_ip": str(ipaddress.ip_address(row["Src IP"])),
        "dst_ip": str(ipaddress.ip_address(row["Dst IP"])),
    }
