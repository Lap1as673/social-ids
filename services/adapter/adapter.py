"""Адаптер CICFlowMeter -> detection-service.

Следит за папкой CSV_DIR, дожидается стабилизации файла (чтобы не читать
недописанный CSV) и отправляет каждую строку-поток в ``/predict``.
"""

import glob
import os
import sys
import time
from pathlib import Path

import httpx
import pandas as pd

DETECTION_URL = os.getenv("DETECTION_URL", "http://detection-service:8001/predict")
CSV_DIR = Path(os.getenv("CSV_DIR", "/app/output"))
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "5"))
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "5"))

# Отключаем буферизацию вывода, чтобы логи было видно сразу
sys.stdout.reconfigure(line_buffering=True)


def list_csv_files() -> list[Path]:
    """Возвращает уникальный список CSV-файлов в CSV_DIR."""
    files = {Path(path) for path in glob.glob(str(CSV_DIR / "*.csv"))}
    files |= {Path(path) for path in glob.glob(str(CSV_DIR / "*_Flow.csv"))}
    return sorted(files)


def file_signature(path: Path) -> tuple[int, int]:
    """Подпись файла: время изменения и размер."""
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def process_csv(file_path: Path) -> tuple[int, int, int]:
    """Отправляет потоки из CSV в детектор.

    Возвращает ``(predictions, attacks, total)``.
    """
    print(f"Processing {file_path.name}...", flush=True)

    df = pd.read_csv(file_path)
    # CICFlowMeter иногда отдаёт заголовки с пробелами — убираем их,
    # чтобы маппинг признаков в detection-service работал предсказуемо.
    df.columns = df.columns.str.strip()
    if "Label" in df.columns:
        df = df.drop(columns=["Label"])

    predictions = 0
    attacks = 0
    with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
        for _, row in df.iterrows():
            payload = {
                key: (0 if pd.isna(value) else value)
                for key, value in row.to_dict().items()
            }
            try:
                response = client.post(DETECTION_URL, json=payload)
                response.raise_for_status()
            except Exception as exc:
                print(f"  Error sending flow: {exc}", flush=True)
                continue

            result = response.json()
            predictions += 1
            if result.get("label") == 1:
                attacks += 1

    print(
        f"Done {file_path.name}: {predictions}/{len(df)} predictions, "
        f"{attacks} attacks",
        flush=True,
    )
    return predictions, attacks, len(df)


def main() -> None:
    print(f"Adapter started. Watching {CSV_DIR}...", flush=True)

    processed: dict[Path, tuple[int, int]] = {}
    seen: dict[Path, tuple[int, int]] = {}

    while True:
        for file_path in list_csv_files():
            try:
                signature = file_signature(file_path)
            except FileNotFoundError:
                continue

            if processed.get(file_path) == signature:
                continue

            # Ждём один цикл, чтобы убедиться, что файл дописан.
            if seen.get(file_path) != signature:
                seen[file_path] = signature
                continue

            predictions, _attacks, total = process_csv(file_path)
            if predictions > 0 or total == 0:
                processed[file_path] = signature
            else:
                print(f"Will retry {file_path.name} on next poll", flush=True)

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
