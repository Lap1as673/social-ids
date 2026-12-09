"""Подготовка датасета CIC-IDS2018: raw CSV -> очищенный parquet.

Что делает скрипт:
    * читает все ``*.csv`` из ``data/raw``;
    * приводит числовые признаки к нужному типу (в т.ч. строковые ``inf``);
    * заменяет ``inf`` на ``NaN`` и заполняет пропуски (train/serve consistency);
    * удаляет строки с отрицательным ``Flow Duration``;
    * удаляет дубликаты потоков (по всем колонкам, кроме ``Timestamp``);
    * удаляет константные и вшитые заголовочные строки;
    * сортирует по времени (важно для честного train/test-сплита);
    * сохраняет parquet и JSON-отчёт о подготовке.
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_RAW_DIR = BASE_DIR / "data" / "raw"
DEFAULT_OUTPUT_FILE = BASE_DIR / "data" / "processed" / "cicids2018_cleaned.parquet"

LABEL_COL = "Label"
TIMESTAMP_COL = "Timestamp"
# Колонки, которые не являются числовыми признаками потока.
NON_FEATURE_COLS = {LABEL_COL, TIMESTAMP_COL}
TIMESTAMP_FORMAT = "%d/%m/%Y %H:%M:%S"

logger = logging.getLogger("prepare_data")


def parse_timestamps(series: pd.Series) -> pd.Series:
    """Разбирает ``Timestamp`` CIC-IDS2018 (формат ``dd/mm/YYYY HH:MM:SS``).

    Основной формат — явный, чтобы pandas не путал день и месяц. Для
    нестандартных значений делается запасная попытка с ``dayfirst=True``.
    """
    if pd.api.types.is_datetime64_any_dtype(series):
        return series

    parsed = pd.to_datetime(series, format=TIMESTAMP_FORMAT, errors="coerce")
    missing = parsed.isna() & series.notna()
    if missing.any():
        parsed.loc[missing] = pd.to_datetime(
            series.loc[missing], errors="coerce", dayfirst=True
        )
    return parsed


def coerce_numeric(df: pd.DataFrame) -> pd.DataFrame:
    """Приводит все неслужебные колонки к числам.

    В CIC-IDS2018 часть признаков (например, ``Flow Byts/s``) может прийти
    как ``object`` из-за ``inf``/``Infinity``. Без явного каста такие
    значения не заменяются и позже ломают обучение.
    """
    for col in df.columns:
        if col in NON_FEATURE_COLS:
            continue
        if pd.api.types.is_numeric_dtype(df[col]):
            continue

        converted = pd.to_numeric(df[col], errors="coerce")
        if converted.notna().any():
            df[col] = converted

    return df


def clean_cicids(df: pd.DataFrame, *, drop_duplicates: bool = True) -> pd.DataFrame:
    """Очищает объединённый датасет."""
    logger.info("Исходный размер: %s", df.shape)

    # 1. Приводим признаки к числам.
    df = coerce_numeric(df)

    feature_cols = [
        c
        for c in df.columns
        if c not in NON_FEATURE_COLS and pd.api.types.is_numeric_dtype(df[c])
    ]

    # 2. inf -> NaN, затем заполняем пропуски нулём.
    #    Ноль используется намеренно: detection-service на инференсе тоже
    #    заполняет отсутствующие признаки нулём, поэтому train/serve совпадают.
    df[feature_cols] = df[feature_cols].replace([np.inf, -np.inf], np.nan)

    nan_cells = int(df[feature_cols].isna().sum().sum())
    if nan_cells:
        logger.info("Обнаружено NaN/inf в признаках: %d ячеек -> 0", nan_cells)

    all_nan_rows = df[feature_cols].isna().all(axis=1)
    if all_nan_rows.any():
        logger.info("Удаляем строки без единого признака: %d", int(all_nan_rows.sum()))
        df = df[~all_nan_rows].copy()

    df[feature_cols] = df[feature_cols].fillna(0.0)

    # 3. Удаляем строки с отрицательным Flow Duration.
    if "Flow Duration" in df.columns:
        neg_mask = df["Flow Duration"] < 0
        if neg_mask.any():
            logger.info("Строк с отрицательным Flow Duration: %d", int(neg_mask.sum()))
        df = df[~neg_mask]

    # 4. Удаляем вшитые заголовки (только текстовые колонки, прежде всего Label).
    for col in df.columns:
        if df[col].dtype == object:
            header_mask = df[col].astype(str).str.strip() == col
            if header_mask.any():
                logger.info(
                    "Вшитые заголовки в колонке %s: %d", col, int(header_mask.sum())
                )
                df = df[~header_mask]

    # 5. Удаляем дубликаты потоков (Timestamp уникален и не должен мешать).
    if drop_duplicates:
        subset = [c for c in df.columns if c != TIMESTAMP_COL]
        before = len(df)
        df = df.drop_duplicates(subset=subset).reset_index(drop=True)
        logger.info("Удалено дубликатов потоков: %d", before - len(df))

    # 6. Удаляем константные (неинформативные) признаки.
    candidates = [c for c in df.columns if c not in NON_FEATURE_COLS]
    nunique = df[candidates].nunique()
    cols_to_drop = nunique[nunique <= 1].index.tolist()
    if cols_to_drop:
        logger.info("Удаляем константные колонки: %s", cols_to_drop)
        df = df.drop(columns=cols_to_drop)

    logger.info("Размер после очистки: %s", df.shape)
    return df


def load_raw(raw_dir: Path) -> pd.DataFrame:
    """Читает все CSV из ``raw_dir`` и объединяет их."""
    csv_files = sorted(glob.glob(str(raw_dir / "*.csv")))
    if not csv_files:
        raise FileNotFoundError(f"CSV-файлы не найдены в {raw_dir}")

    frames = []
    for path in csv_files:
        logger.info("Загрузка %s...", Path(path).name)
        df = pd.read_csv(path, low_memory=False)
        df.columns = [str(c).strip() for c in df.columns]
        if TIMESTAMP_COL in df.columns:
            df[TIMESTAMP_COL] = parse_timestamps(df[TIMESTAMP_COL])
        frames.append(df)

    return pd.concat(frames, ignore_index=True)


def build_report(cleaned: pd.DataFrame, raw_rows: int, raw_files: list[str]) -> dict:
    """Формирует JSON-отчёт о подготовке данных."""
    report: dict = {
        "raw_files": raw_files,
        "rows_raw": raw_rows,
        "rows_clean": int(len(cleaned)),
        "columns": list(cleaned.columns),
        "column_count": int(cleaned.shape[1]),
    }

    if LABEL_COL in cleaned.columns:
        counts = cleaned[LABEL_COL].value_counts()
        report["label_counts"] = {str(k): int(v) for k, v in counts.items()}

    if TIMESTAMP_COL in cleaned.columns and cleaned[TIMESTAMP_COL].notna().any():
        report["period_start"] = str(cleaned[TIMESTAMP_COL].min())
        report["period_end"] = str(cleaned[TIMESTAMP_COL].max())

    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Подготовка датасета CIC-IDS2018")
    parser.add_argument("--raw-dir", default=str(DEFAULT_RAW_DIR), help="Папка с raw CSV")
    parser.add_argument(
        "--output", default=str(DEFAULT_OUTPUT_FILE), help="Путь к выходному parquet"
    )
    parser.add_argument(
        "--keep-duplicates",
        action="store_true",
        help="Не удалять дубликаты потоков",
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s | %(levelname)-7s | %(message)s",
    )

    raw_dir = Path(args.raw_dir)
    output_file = Path(args.output)

    full_df = load_raw(raw_dir)
    raw_rows = len(full_df)
    raw_files = sorted(p.name for p in raw_dir.glob("*.csv"))

    # Сортировка по времени — основа для хронологического train/test-сплита.
    if TIMESTAMP_COL in full_df.columns and full_df[TIMESTAMP_COL].notna().any():
        full_df = full_df.sort_values(TIMESTAMP_COL).reset_index(drop=True)
        logger.info(
            "Период данных: %s — %s",
            full_df[TIMESTAMP_COL].min(),
            full_df[TIMESTAMP_COL].max(),
        )
    else:
        logger.warning(
            "%s отсутствует или не распознан — хронологический сплит будет недоступен",
            TIMESTAMP_COL,
        )

    cleaned_df = clean_cicids(
        full_df, drop_duplicates=not args.keep_duplicates
    )

    output_file.parent.mkdir(parents=True, exist_ok=True)
    cleaned_df.to_parquet(output_file, index=False)
    logger.info("Сохранено в %s", output_file)

    report = build_report(cleaned_df, raw_rows, raw_files)
    report_path = output_file.parent / "prepare_report.json"
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    logger.info("Отчёт сохранён в %s", report_path)


if __name__ == "__main__":
    main()
