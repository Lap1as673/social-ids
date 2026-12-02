import pandas as pd
import httpx
import time
import glob
import os
import sys

DETECTION_URL = os.getenv("DETECTION_URL", "http://detection-service:8001/predict")
CSV_DIR = os.getenv("CSV_DIR", "/app/output")

# Отключаем буферизацию вывода
sys.stdout.reconfigure(line_buffering=True)

def process_csv(file_path):
    print(f"Processing {file_path}...", flush=True)
    try:
        df = pd.read_csv(file_path)
        if 'Label' in df.columns:
            df = df.drop(columns=['Label'])
        
        with httpx.Client() as client:
            for _, row in df.iterrows():
                payload = row.to_dict()
                payload = {k: (0 if pd.isna(v) else v) for k, v in payload.items()}
                
                try:
                    resp = client.post(DETECTION_URL, json=payload, timeout=2.0)
                    if resp.status_code == 200:
                        result = resp.json()
                        print(f"Prediction: {result['label']} (conf={result['confidence']:.2f})", flush=True)
                except Exception as e:
                    print(f"Error sending to detector: {e}", flush=True)
    except Exception as e:
        print(f"Error reading {file_path}: {e}", flush=True)

def main():
    print(f"Adapter started. Watching {CSV_DIR}...", flush=True)
    processed_files = set()
    while True:
        # Ищем все CSV-файлы, включая те, что имеют суффикс _Flow
        csv_files = glob.glob(os.path.join(CSV_DIR, "*.csv")) + \
                    glob.glob(os.path.join(CSV_DIR, "*_Flow.csv"))
        
        for file in csv_files:
            if file in processed_files:
                continue
            process_csv(file)
            processed_files.add(file)
        
        time.sleep(5)

if __name__ == "__main__":
    main()