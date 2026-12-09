"""Обучение моделей IDS на датасете CIC-IDS2018.

Бинарная задача: ``BENIGN`` vs ``ATTACK`` (RandomForest, LightGBM, CatBoost).
Многоклассовая задача: тип атаки (RandomForest).

Принципы, которые важны для честной оценки:
    * данные дедуплицируются по признакам до разделения на выборки;
    * по умолчанию выборки делятся **стратифицированно и случайно**: для
      этого датасета (один день наблюдений) атаки сконцентрированы в
      узком временном окне, и чисто хронологический сплит оставляет в test
      почти одни BENIGN. Режим ``--split chronological`` доступен, но
      требует разнесённого по времени трафика, иначе метрики нестабильны;
    * порог классификации подбирается на валидационной части, а не на test;
    * кроме Macro-F1 и MCC считаются ROC-AUC, PR-AUC, recall/FPR атаки;
    * рядом с моделями сохраняется ``model_meta.json`` с признаками,
      метриками, порогом и хэшем датасета.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import warnings
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    average_precision_score,
    classification_report,
    confusion_matrix,
    f1_score,
    matthews_corrcoef,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import LabelEncoder

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_FILE = BASE_DIR / "data" / "processed" / "cicids2018_cleaned.parquet"
DEFAULT_MODELS_DIR = BASE_DIR / "models"

RANDOM_STATE = 42
TEST_SIZE = 0.2
VAL_SIZE = 0.1
SPLIT_MODE = "stratified"
RARE_CLASS_THRESHOLD = 1000

# Единый список признаков (белый список). Должен совпадать с
# ``services/ml/models/feature_cols.txt`` и алиасами в
# ``services/detection-service/app/features.py``.
ALLOWED_FEATURES = [
    "Flow Duration",
    "Tot Fwd Pkts",
    "Tot Bwd Pkts",
    "TotLen Fwd Pkts",
    "TotLen Bwd Pkts",
    "Fwd Pkt Len Max",
    "Fwd Pkt Len Min",
    "Fwd Pkt Len Mean",
    "Fwd Pkt Len Std",
    "Bwd Pkt Len Max",
    "Bwd Pkt Len Min",
    "Bwd Pkt Len Mean",
    "Bwd Pkt Len Std",
    "Pkt Len Min",
    "Pkt Len Max",
    "Pkt Len Mean",
    "Pkt Len Std",
    "Pkt Size Avg",
    "Fwd Seg Size Avg",
    "Bwd Seg Size Avg",
    "Fwd Header Len",
    "Bwd Header Len",
    "Down/Up Ratio",
    "Fwd Act Data Pkts",
]

DATA_FILE = DEFAULT_DATA_FILE
MODELS_DIR = DEFAULT_MODELS_DIR

# Не скрываем все предупреждения подряд, только заведомо шумные.
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")

logger = logging.getLogger("train_cicids")


# ---------------------------------------------------------------------------
# Загрузка и подготовка
# ---------------------------------------------------------------------------
def _find_label_column(df: pd.DataFrame) -> str:
    if "Label" in df.columns:
        return "Label"
    candidates = [c for c in df.columns if "label" in c.lower()]
    return candidates[0] if candidates else df.columns[-1]


def load_and_prepare(binary: bool = True) -> tuple[pd.DataFrame, list[str], str]:
    """Загружает датасет: ``binary=True`` — BENIGN vs ATTACK, иначе — типы атак."""
    logger.info("Загрузка данных из %s...", DATA_FILE)
    df = pd.read_parquet(DATA_FILE)

    if "Timestamp" not in df.columns:
        raise ValueError("Timestamp не найден! Перезапустите prepare_data.py")

    df = df.sort_values("Timestamp").reset_index(drop=True)

    label_col = _find_label_column(df)

    # Отбрасываем строки без метки: иначе .str.upper() даст класс "NAN".
    missing_labels = df[label_col].isna().sum()
    if missing_labels:
        logger.warning("Удаляем строки без метки: %d", int(missing_labels))
        df = df[df[label_col].notna()].reset_index(drop=True)

    df[label_col] = df[label_col].astype(str).str.strip()

    feature_cols = [c for c in ALLOWED_FEATURES if c in df.columns]
    missing_features = sorted(set(ALLOWED_FEATURES) - set(feature_cols))
    if missing_features:
        logger.warning("В датасете отсутствуют признаки: %s", missing_features)

    if binary:
        df["is_attack"] = (df[label_col].str.upper() != "BENIGN").astype(int)
        target_col = "is_attack"
        dist = df[target_col].value_counts().to_dict()
        ratio = df[target_col].mean()
        logger.info("Бинарная задача: %s (доля атак %.2f%%)", dist, ratio * 100)
    else:
        df["attack_type"] = df[label_col].str.upper()
        counts = df["attack_type"].value_counts()
        rare_classes = counts[counts < RARE_CLASS_THRESHOLD].index
        if len(rare_classes):
            logger.info(
                "Схлопываем в OTHER редкие классы (<%d): %s",
                RARE_CLASS_THRESHOLD,
                list(rare_classes),
            )
        df.loc[df["attack_type"].isin(rare_classes), "attack_type"] = "OTHER"
        target_col = "attack_type"
        logger.info("Многоклассовая задача:\n%s", df[target_col].value_counts())

    return df, feature_cols, target_col


# ---------------------------------------------------------------------------
# Утилиты
# ---------------------------------------------------------------------------
def deduplicate(
    df: pd.DataFrame, feature_cols: list[str], target_col: str
) -> pd.DataFrame:
    """Удаляет дубликаты по признакам и сообщает о конфликтах меток."""
    dup_mask = df.duplicated(subset=feature_cols, keep=False)
    if dup_mask.any():
        duplicated = df.loc[dup_mask, feature_cols + [target_col]]
        conflicts = duplicated.groupby(feature_cols, observed=True)[target_col].nunique()
        n_conflicts = int((conflicts > 1).sum())
        if n_conflicts:
            logger.warning(
                "Найдено %d групп с одинаковыми признаками, но разными метками "
                "(останется первая)",
                n_conflicts,
            )

    before = len(df)
    df = df.drop_duplicates(subset=feature_cols, keep="first").reset_index(drop=True)
    logger.info("Удалено дубликатов: %d (осталось %d)", before - len(df), len(df))
    return df


def _to_matrix(df: pd.DataFrame, feature_cols: list[str]) -> np.ndarray:
    # Защитный каст: даже если prepare_data не привёл колонку к числу.
    frame = df[feature_cols].apply(pd.to_numeric, errors="coerce")
    X = frame.to_numpy(dtype=np.float64)
    return np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)


def _chronological_split(
    X: np.ndarray, y: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Делит данные по времени: train -> val -> test (без перемешивания)."""
    n = len(X)
    if n < 20:
        raise ValueError(f"Слишком мало данных для сплита: {n}")

    n_test = max(1, int(round(n * TEST_SIZE)))
    n_rest = n - n_test
    n_val = max(1, int(round(n_rest * VAL_SIZE))) if VAL_SIZE > 0 else 0
    n_train = n_rest - n_val

    return (
        X[:n_train],
        X[n_train : n_train + n_val],
        X[n_train + n_val :],
        y[:n_train],
        y[n_train : n_train + n_val],
        y[n_train + n_val :],
    )


def _stratified_split(
    X: np.ndarray, y: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Стратифицированный случайный сплит (гарантирует классы в test/val)."""
    try:
        X_trainval, X_test, y_trainval, y_test = train_test_split(
            X,
            y,
            test_size=TEST_SIZE,
            random_state=RANDOM_STATE,
            stratify=y,
        )
    except ValueError as exc:
        # Например, в каком-то классе всего один пример — стратификация невозможна.
        logger.warning("Стратификация невозможна (%s), использую случайный сплит", exc)
        X_trainval, X_test, y_trainval, y_test = train_test_split(
            X, y, test_size=TEST_SIZE, random_state=RANDOM_STATE
        )

    if VAL_SIZE > 0 and len(X_trainval) > 10:
        val_fraction = VAL_SIZE / (1.0 - TEST_SIZE)
        try:
            X_train, X_val, y_train, y_val = train_test_split(
                X_trainval,
                y_trainval,
                test_size=val_fraction,
                random_state=RANDOM_STATE,
                stratify=y_trainval,
            )
        except ValueError as exc:
            logger.warning("Стратификация val невозможна (%s), случайный сплит", exc)
            X_train, X_val, y_train, y_val = train_test_split(
                X_trainval,
                y_trainval,
                test_size=val_fraction,
                random_state=RANDOM_STATE,
            )
    else:
        X_train, y_train = X_trainval, y_trainval
        X_val = X_train[:0]
        y_val = y_train[:0]

    return X_train, X_val, X_test, y_train, y_val, y_test


def split_data(
    X: np.ndarray, y: np.ndarray, mode: str = SPLIT_MODE
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Делит данные на train/val/test выбранным способом и логирует состав."""
    if mode == "chronological":
        parts = _chronological_split(X, y)
    else:
        parts = _stratified_split(X, y)

    y_train, y_val, y_test = parts[3], parts[4], parts[5]
    logger.info(
        "Сплит (%s): train=%d | val=%d | test=%d",
        mode,
        len(y_train),
        len(y_val),
        len(y_test),
    )
    for name, labels in (("train", y_train), ("val", y_val), ("test", y_test)):
        values, counts = np.unique(labels, return_counts=True)
        logger.info(
            "  %-5s: %s", name, dict(zip(values.tolist(), counts.tolist()))
        )
        if mode == "chronological" and len(values) > 1:
            minority_ratio = counts.min() / len(labels) if len(labels) else 0.0
            if minority_ratio < 0.01:
                logger.warning(
                    "  %-5s: редкий класс занимает %.3f%% — метрики нестабильны. "
                    "Используйте --split stratified или данные за несколько периодов.",
                    name,
                    minority_ratio * 100,
                )
        elif mode == "chronological" and len(values) < 2:
            logger.warning(
                "  %-5s содержит только один класс — метрики будут нестабильны. "
                "Используйте --split stratified или данные за несколько периодов.",
                name,
            )

    return parts


def _positive_proba(model, X: np.ndarray) -> np.ndarray:
    """Вероятность класса «атака» (1) независимо от порядка классов модели."""
    proba = model.predict_proba(X)
    classes = list(getattr(model, "classes_", []))
    if 1 in classes:
        return proba[:, classes.index(1)]
    if proba.ndim == 2 and proba.shape[1] == 1:
        return proba[:, 0]
    return proba[:, -1]


def _safe_auc(fn, y_true: np.ndarray, proba: np.ndarray) -> float | None:
    try:
        return float(fn(y_true, proba))
    except ValueError:
        return None


def binary_metrics(
    y_true: np.ndarray, proba: np.ndarray, threshold: float
) -> dict:
    """Полный набор метрик для бинарного детектора."""
    pred = (proba >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, pred, labels=[0, 1]).ravel()

    attack_precision = tp / (tp + fp) if (tp + fp) else 0.0
    attack_recall = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0

    return {
        "threshold": float(threshold),
        "macro_f1": float(f1_score(y_true, pred, average="macro", zero_division=0)),
        "mcc": float(matthews_corrcoef(y_true, pred)),
        "roc_auc": _safe_auc(roc_auc_score, y_true, proba),
        "pr_auc": _safe_auc(average_precision_score, y_true, proba),
        "attack_precision": float(attack_precision),
        "attack_recall": float(attack_recall),
        "false_positive_rate": float(fpr),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def best_threshold(y_true: np.ndarray, proba: np.ndarray) -> float:
    """Подбирает порог по F1 класса «атака» на валидационной выборке."""
    if len(np.unique(y_true)) < 2:
        logger.warning(
            "В валидационной выборке только один класс — порог 0.5 по умолчанию"
        )
        return 0.5

    best_t, best_score = 0.5, -1.0
    for threshold in np.arange(0.05, 0.96, 0.01):
        pred = (proba >= threshold).astype(int)
        score = f1_score(y_true, pred, average="binary", pos_label=1, zero_division=0)
        if score > best_score:
            best_t, best_score = float(threshold), float(score)
    return best_t


def report_feature_importance(model, feature_cols: list[str]) -> None:
    importances = pd.Series(model.feature_importances_, index=feature_cols)
    importances = importances.sort_values(ascending=False)
    logger.info("Важность признаков (топ-10):\n%s", importances.head(10).to_string())
    if importances.iloc[0] > 0.5:
        logger.warning(
            "Признак %s доминирует (%.1f%%) — проверьте на утечку",
            importances.index[0],
            importances.iloc[0] * 100,
        )


# ---------------------------------------------------------------------------
# Обучение
# ---------------------------------------------------------------------------
def _build_models() -> dict:
    return {
        "RandomForest": (
            RandomForestClassifier(
                n_estimators=100,
                max_depth=30,
                random_state=RANDOM_STATE,
                n_jobs=-1,
                class_weight="balanced",
            ),
            "randomforest_cicids.pkl",
        ),
        "LightGBM": (
            LGBMClassifier(
                n_estimators=100,
                random_state=RANDOM_STATE,
                n_jobs=-1,
                class_weight="balanced",
                verbosity=-1,
            ),
            "lightgbm_cicids.pkl",
        ),
        "CatBoost": (
            CatBoostClassifier(
                iterations=100,
                random_seed=RANDOM_STATE,
                verbose=False,
                auto_class_weights="Balanced",
            ),
            "catboost_cicids.pkl",
        ),
    }


def train_binary(
    df: pd.DataFrame, feature_cols: list[str], target_col: str
) -> dict:
    """Обучает бинарные модели и возвращает их метрики."""
    logger.info("%s", "=" * 50)
    logger.info("БИНАРНАЯ КЛАССИФИКАЦИЯ (Benign vs Attack)")
    logger.info("%s", "=" * 50)

    df = deduplicate(df, feature_cols, target_col)
    X = _to_matrix(df, feature_cols)
    y = df[target_col].to_numpy()

    X_train, X_val, X_test, y_train, y_val, y_test = split_data(X, y, SPLIT_MODE)

    results: dict = {}
    trained: dict = {}

    for name, (model, filename) in _build_models().items():
        logger.info("Обучение %s...", name)
        model.fit(X_train, y_train)

        val_proba = _positive_proba(model, X_val)
        threshold = best_threshold(y_val, val_proba)

        test_proba = _positive_proba(model, X_test)
        metrics = binary_metrics(y_test, test_proba, threshold)
        results[name] = metrics

        pred = (test_proba >= threshold).astype(int)
        logger.info(
            "%s: Macro-F1=%.4f | MCC=%.4f | ROC-AUC=%s | PR-AUC=%s | "
            "attack recall=%.4f | FPR=%.4f | threshold=%.2f",
            name,
            metrics["macro_f1"],
            metrics["mcc"],
            _fmt(metrics["roc_auc"]),
            _fmt(metrics["pr_auc"]),
            metrics["attack_recall"],
            metrics["false_positive_rate"],
            threshold,
        )
        logger.info(
            "\n%s",
            classification_report(
                y_test,
                pred,
                labels=[0, 1],
                target_names=["Benign", "Attack"],
                zero_division=0,
            ),
        )

        joblib.dump(model, MODELS_DIR / filename)
        trained[name] = model

    report_feature_importance(trained["RandomForest"], feature_cols)

    logger.info("Итоговое сравнение (бинарная задача):")
    for name, metrics in results.items():
        logger.info(
            "  %-13s Macro-F1=%.4f MCC=%.4f ROC-AUC=%s PR-AUC=%s",
            name,
            metrics["macro_f1"],
            metrics["mcc"],
            _fmt(metrics["roc_auc"]),
            _fmt(metrics["pr_auc"]),
        )

    return results


def train_multiclass(
    df: pd.DataFrame, feature_cols: list[str], target_col: str
) -> dict:
    """Обучает многоклассовую модель (типы атак)."""
    logger.info("%s", "=" * 50)
    logger.info("МНОГОКЛАССОВАЯ КЛАССИФИКАЦИЯ (типы атак)")
    logger.info("%s", "=" * 50)

    df = deduplicate(df, feature_cols, target_col)
    X = _to_matrix(df, feature_cols)
    y = df[target_col].to_numpy()

    encoder = LabelEncoder()
    y_encoded = encoder.fit_transform(y)

    X_train, X_val, X_test, y_train, y_val, y_test = split_data(
        X, y_encoded, SPLIT_MODE
    )
    # Валидация здесь не нужна, но объединяем train+val, чтобы не терять данные.
    X_train = np.concatenate([X_train, X_val])
    y_train = np.concatenate([y_train, y_val])

    logger.info("Классы: %s", list(encoder.classes_))

    model = RandomForestClassifier(
        n_estimators=100,
        max_depth=30,
        random_state=RANDOM_STATE,
        n_jobs=-1,
        class_weight="balanced",
    )
    model.fit(X_train, y_train)
    y_pred = model.predict(X_test)

    macro_f1 = float(f1_score(y_test, y_pred, average="macro", zero_division=0))
    all_labels = np.arange(len(encoder.classes_))
    logger.info("Macro-F1: %.4f", macro_f1)
    logger.info(
        "\n%s",
        classification_report(
            y_test,
            y_pred,
            labels=all_labels,
            target_names=encoder.classes_,
            zero_division=0,
        ),
    )

    cm = confusion_matrix(y_test, y_pred, labels=all_labels)
    logger.info("Confusion Matrix (строки = истинные, столбцы = предсказанные):")
    logger.info("Классы: %s", list(encoder.classes_))
    logger.info("\n%s", cm)

    joblib.dump(model, MODELS_DIR / "rf_multiclass.pkl")
    joblib.dump(encoder, MODELS_DIR / "label_encoder.pkl")

    return {
        "macro_f1": macro_f1,
        "classes": [str(c) for c in encoder.classes_],
        "confusion_matrix": cm.tolist(),
    }


# ---------------------------------------------------------------------------
# Служебное
# ---------------------------------------------------------------------------
def _fmt(value) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Обучение моделей IDS (CIC-IDS2018)")
    parser.add_argument("--data-file", default=str(DEFAULT_DATA_FILE))
    parser.add_argument("--models-dir", default=str(DEFAULT_MODELS_DIR))
    parser.add_argument(
        "--skip-multiclass", action="store_true", help="Не обучать многоклассовую модель"
    )
    parser.add_argument(
        "--split",
        choices=["stratified", "chronological"],
        default="stratified",
        help=(
            "Стратегия сплита. stratified (по умолчанию) — сбалансированные "
            "выборки; chronological — по времени (нужен трафик за несколько периодов)"
        ),
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> dict:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s | %(levelname)-7s | %(message)s",
    )

    global DATA_FILE, MODELS_DIR, SPLIT_MODE
    DATA_FILE = Path(args.data_file)
    MODELS_DIR = Path(args.models_dir)
    SPLIT_MODE = args.split
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    if not DATA_FILE.exists():
        raise FileNotFoundError(
            f"{DATA_FILE} не найден. Сначала выполните: make ml-prepare"
        )

    # 1. Бинарная классификация
    df_bin, feature_cols, target_bin = load_and_prepare(binary=True)

    with open(MODELS_DIR / "feature_cols.txt", "w", encoding="utf-8") as fh:
        fh.write("\n".join(feature_cols) + "\n")

    binary_results = train_binary(df_bin, feature_cols, target_bin)

    meta: dict = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data_file": str(DATA_FILE),
        "data_sha256": _sha256(DATA_FILE),
        "features": feature_cols,
        "feature_count": len(feature_cols),
        "split": {
            "type": SPLIT_MODE,
            "test_size": TEST_SIZE,
            "val_size": VAL_SIZE,
            "random_state": RANDOM_STATE,
        },
        "binary_models": binary_results,
    }

    # 2. Многоклассовая классификация
    if not args.skip_multiclass:
        logger.info("%s", "=" * 50)
        logger.info("ПЕРЕХОД К МНОГОКЛАССОВОЙ КЛАССИФИКАЦИИ")
        logger.info("%s", "=" * 50)
        df_multi, _, target_multi = load_and_prepare(binary=False)
        meta["multiclass_model"] = train_multiclass(
            df_multi, feature_cols, target_multi
        )

    with open(MODELS_DIR / "model_meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)

    logger.info("Готово. Модели и model_meta.json сохранены в %s", MODELS_DIR)
    return meta


if __name__ == "__main__":
    main()
