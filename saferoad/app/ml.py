"""ML: оценка относительной вероятности тяжёлого ДТП (тяжесть >= 2).

Методика (честная для временных данных):
- признаки: час, день недели, месяц, регион, погода, состояние дороги, число ТС;
  число пострадавших НЕ используется — оно известно только после аварии (утечка);
- разбиение ПО ВРЕМЕНИ: 70% старейших записей — обучение, следующие 15% — валидация (выбор модели), последние 15% — тест;
  тест не участвует ни в обучении, ни в выборе модели;
- кандидаты: логистическая регрессия (интерпретируемая) и градиентный бустинг (HistGradientBoosting);
- базовая линия: DummyClassifier (самый частый класс);
- метрики: precision, recall, F1, ROC-AUC, PR-AUC; калибровка и Brier — чтобы показать, что оценка не равна вероятности.
"""
import json
from datetime import datetime

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

from .config import MODEL_DIR
from .db import query_df
from .logger import logger
from .pipeline import DataError

CAT = ["hour", "weekday", "month", "region", "weather", "road_condition"]
NUM = ["vehicles"]
FEATURES = CAT + NUM
MIN_ROWS = 300
FEATURE_RU = {"hour": "час", "weekday": "день недели", "month": "месяц", "region": "район", "weather": "погода",
              "road_condition": "состояние дороги", "vehicles": "число ТС"}

DISCLAIMER = ("Это относительная оценка по историческим данным, а не вероятность конкретной аварии. "
              "Оценки не калибровались (см. таблицу калибровки), модель не проверялась на внешних данных; "
              "корреляция не означает причинность.")


def _paths(dataset_id: int):
    return MODEL_DIR / f"model_{dataset_id}.joblib", MODEL_DIR / f"metrics_{dataset_id}.json"


def _load(dataset_id: int) -> pd.DataFrame:
    df = query_df(
        "SELECT date, acc_hour AS hr, weekday, acc_month AS mo, region, weather, road_condition, vehicles, severity "
        "FROM accidents WHERE dataset_id=? AND severity IS NOT NULL ORDER BY date", (dataset_id,))
    return df.rename(columns={"hr": "hour", "mo": "month"})


def _prep_cat(df: pd.DataFrame) -> pd.DataFrame:
    x = df[FEATURES].copy()
    for c in ("hour", "weekday", "month"):   # числа -> одинаковые строки при обучении и предсказании
        v = pd.to_numeric(x[c], errors="coerce")
        x[c] = v.map(lambda a: "неизвестно" if pd.isna(a) else str(int(a)))
    for c in ("region", "weather", "road_condition"):
        x[c] = x[c].astype(object).where(x[c].notna(), "неизвестно").astype(str)
    x["vehicles"] = pd.to_numeric(x["vehicles"], errors="coerce")
    return x


def _build_logreg() -> Pipeline:
    pre = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore", min_frequency=10), CAT),
        ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), NUM),
    ])
    return Pipeline([("pre", pre), ("clf", LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42))])


def _build_gbm() -> Pipeline:
    pre = ColumnTransformer([
        ("cat", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=np.nan, encoded_missing_value=np.nan), CAT),
        ("num", "passthrough", NUM),
    ])
    clf = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.1, class_weight="balanced", random_state=42,
                                         categorical_features=[True] * len(CAT) + [False] * len(NUM))
    return Pipeline([("pre", pre), ("clf", clf)])


def _scores(y, proba, thr=0.5) -> dict:
    pred = (proba >= thr).astype(int)
    return {"precision": round(float(precision_score(y, pred, zero_division=0)), 4),
            "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
            "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
            "roc_auc": round(float(roc_auc_score(y, proba)), 4),
            "pr_auc": round(float(average_precision_score(y, proba)), 4),
            "accuracy": round(float((pred == y).mean()), 4)}


def train(dataset_id: int) -> dict:
    df = _load(dataset_id)
    if len(df) < MIN_ROWS:
        raise DataError(f"Для обучения нужно хотя бы {MIN_ROWS} записей с известной тяжестью (сейчас {len(df)}).")
    y = (df["severity"] >= 2).astype(int).reset_index(drop=True)
    if y.nunique() < 2:
        raise DataError("В данных только один класс тяжести — обучить классификатор нельзя.")

    n = len(df)
    i1, i2 = int(n * 0.70), int(n * 0.85)      # данные отсортированы по дате -> разбиение по времени
    X = _prep_cat(df).reset_index(drop=True)
    X_tr, X_va, X_te = X.iloc[:i1], X.iloc[i1:i2], X.iloc[i2:]
    y_tr, y_va, y_te = y.iloc[:i1], y.iloc[i1:i2], y.iloc[i2:]
    if min(y_tr.nunique(), y_va.nunique(), y_te.nunique()) < 2:
        raise DataError("В одной из выборок (обучение / валидация / тест) остался один класс — недостаточно данных.")

    candidates, fitted = [], {}
    for name, label, builder in (("logreg", "Логистическая регрессия", _build_logreg),
                                 ("gbm", "Градиентный бустинг", _build_gbm)):
        m = builder().fit(X_tr, y_tr)
        fitted[name] = m
        va = _scores(y_va, m.predict_proba(X_va)[:, 1])
        te = _scores(y_te, m.predict_proba(X_te)[:, 1])
        candidates.append({"name": name, "label": label, "val": va, "test": te})
    chosen = max(candidates, key=lambda c: c["val"]["pr_auc"])       # выбор — по валидации, не по тесту
    model = fitted[chosen["name"]]

    proba = model.predict_proba(X_te)[:, 1]
    pred = (proba >= 0.5).astype(int)
    base = DummyClassifier(strategy="most_frequent").fit(X_tr, y_tr)
    bpred = base.predict(X_te)
    tn, fp, fn, tp = confusion_matrix(y_te, pred, labels=[0, 1]).ravel()
    train_scores = model.predict_proba(X_tr)[:, 1]
    q1, q2 = np.quantile(train_scores, [0.33, 0.66])

    # калибровка на тесте: средняя оценка против фактической доли тяжёлых по децилям
    bins = pd.qcut(pd.Series(proba).rank(method="first"), 10, labels=False)
    calib = [{"bin": int(b) + 1, "mean_score": round(float(proba[bins == b].mean()), 3),
              "observed_rate": round(float(y_te.values[bins == b].mean()), 3), "n": int((bins == b).sum())} for b in range(10)]

    # важность признаков (перестановкой, на выборке из теста): работает для любой модели
    take = min(5000, len(X_te))
    idx = np.random.default_rng(0).choice(len(X_te), take, replace=False)
    pi = permutation_importance(model, X_te.iloc[idx], y_te.iloc[idx], scoring="roc_auc", n_repeats=3, random_state=0, n_jobs=1)
    importance = sorted(({"feature": FEATURE_RU[f], "drop_roc_auc": round(float(v), 4)} for f, v in zip(FEATURES, pi.importances_mean)),
                        key=lambda r: -r["drop_roc_auc"])

    up, down = [], []
    if chosen["name"] == "logreg":
        names = model.named_steps["pre"].get_feature_names_out()
        coef = model.named_steps["clf"].coef_[0]
        order = np.argsort(coef)
        pretty = lambda nm: nm.replace("cat__", "").replace("num__", "").replace("_", " = ", 1)  # noqa: E731
        up = [{"feature": pretty(names[i]), "weight": round(float(coef[i]), 3)} for i in order[::-1][:8]]
        down = [{"feature": pretty(names[i]), "weight": round(float(coef[i]), 3)} for i in order[:8]]

    metrics = {
        "dataset_id": dataset_id, "trained_at": datetime.now().isoformat(timespec="seconds"),
        "sklearn_version": sklearn.__version__,
        "task": "Классификация: тяжёлое ДТП (тяжесть ≥ 2) против лёгкого",
        "split": "по времени: 70% старейших записей — обучение, следующие 15% — валидация (выбор модели), последние 15% — тест",
        "n_train": int(len(X_tr)), "n_val": int(len(X_va)), "n_test": int(len(X_te)),
        "train_period": [df["date"].iloc[0], df["date"].iloc[i1 - 1]],
        "val_period": [df["date"].iloc[i1], df["date"].iloc[i2 - 1]],
        "test_period": [df["date"].iloc[i2], df["date"].iloc[-1]],
        "positive_rate_train": round(float(y_tr.mean()), 4), "positive_rate_test": round(float(y_te.mean()), 4),
        "candidates": candidates, "chosen": chosen["name"], "chosen_label": chosen["label"],
        "model": {**chosen["test"]},
        "baseline": {"precision": round(float(precision_score(y_te, bpred, zero_division=0)), 4),
                     "recall": round(float(recall_score(y_te, bpred, zero_division=0)), 4),
                     "f1": round(float(f1_score(y_te, bpred, zero_division=0)), 4), "roc_auc": 0.5,
                     "pr_auc": round(float(y_te.mean()), 4), "accuracy": round(float((bpred == y_te).mean()), 4)},
        "confusion": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "brier": round(float(brier_score_loss(y_te, proba)), 4), "calibration": calib,
        "thresholds": {"low_medium": float(q1), "medium_high": float(q2)},
        "importance": importance, "top_up": up, "top_down": down,
        "features": FEATURES, "excluded": ["casualties (утечка: известно только после ДТП)"],
        "disclaimer": DISCLAIMER,
    }
    mp, jp = _paths(dataset_id)
    joblib.dump(model, mp)
    jp.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Модель обучена: dataset=%s выбрана=%s train=%s test=%s F1=%s AUC=%s", dataset_id, chosen["name"],
                len(X_tr), len(X_te), metrics["model"]["f1"], metrics["model"]["roc_auc"])
    return metrics


def get_metrics(dataset_id: int) -> dict | None:
    _, jp = _paths(dataset_id)
    return json.loads(jp.read_text(encoding="utf-8")) if jp.exists() else None


def needs_retrain(dataset_id: int) -> bool:
    """True, если модели нет или она сохранена другой версией scikit-learn."""
    mp, _ = _paths(dataset_id)
    m = get_metrics(dataset_id)
    return not mp.exists() or not m or m.get("sklearn_version") != sklearn.__version__


CATEGORIES = {"low": "Пониженный", "medium": "Средний", "high": "Повышенный"}


def predict(dataset_id: int, params: dict) -> dict:
    mp, _ = _paths(dataset_id)
    m = get_metrics(dataset_id)
    if not mp.exists() or not m:
        raise DataError("Модель ещё не обучена. Нажмите «Обучить модель».")
    row = _prep_cat(pd.DataFrame([{c: params.get(c) for c in FEATURES}]))
    try:
        if m.get("sklearn_version") != sklearn.__version__:
            raise ValueError("sklearn version mismatch")
        model = joblib.load(mp)
        score = float(model.predict_proba(row)[0, 1])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Переобучение модели для набора %s из-за несовместимости (%s)", dataset_id, exc)
        m = train(dataset_id)
        model = joblib.load(mp)
        score = float(model.predict_proba(row)[0, 1])
    t = m["thresholds"]
    cat = "low" if score < t["low_medium"] else ("medium" if score < t["medium_high"] else "high")
    return {"score": round(score, 3), "category": cat, "category_label": CATEGORIES[cat] + " относительный уровень",
            "model": m.get("chosen_label", ""), "disclaimer": DISCLAIMER,
            "explanation": "Категория определяется положением оценки среди оценок обучающей выборки (трети: нижняя / средняя / верхняя)."}
