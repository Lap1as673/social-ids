import joblib
import logging
import pandas as pd
import os
from pathlib import Path

from app.features import normalize_flow

# Путь к папке с моделями (монтируется через volume в docker-compose)
MODELS_DIR = Path(os.getenv("MODELS_DIR", "/app/models"))

logger = logging.getLogger(__name__)

class DetectionModel:
    def __init__(self, model_name="catboost_cicids.pkl"):
        self.model_path = MODELS_DIR / model_name
        self.feature_cols_path = MODELS_DIR / "feature_cols.txt"
        self._warned_all_zero = False

        print(f"Loading model from {self.model_path}...")
        self.model = joblib.load(self.model_path)

        print(f"Loading feature columns from {self.feature_cols_path}...")
        with open(self.feature_cols_path, "r") as f:
            self.feature_cols = [line.strip() for line in f if line.strip()]

        print(f"Model loaded. Features: {len(self.feature_cols)}")

    def predict(self, data: dict) -> tuple[int, float]:
        """Принимает словарь с признаками, возвращает (label, confidence).

        Имена признаков могут быть как каноническими (CIC-IDS2018), так и
        из CICFlowMeter — они приводятся к каноническим в ``normalize_flow``.
        """
        normalized = normalize_flow(data, self.feature_cols)

        if not any(normalized.values()) and not self._warned_all_zero:
            logger.warning(
                "All %d model features are zero after normalization. "
                "Check that input column names match CICFlowMeter/CIC-IDS2018 aliases.",
                len(self.feature_cols),
            )
            self._warned_all_zero = True

        # Создаем DataFrame с нужными колонками и порядком
        X = pd.DataFrame([normalized], columns=self.feature_cols)

        # Проверка на NaN/inf (чтобы избежать ошибок)
        X = X.replace([float('inf'), float('-inf')], 0).fillna(0)

        # Предсказание
        pred = self.model.predict(X)[0]
        # Вероятность (если модель поддерживает)
        try:
            proba = self.model.predict_proba(X)[0].max()
        except AttributeError:
            proba = 1.0 if pred == 1 else 1.0

        return int(pred), float(proba)

model = DetectionModel()
