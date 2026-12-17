"""ИИ-модули поверх хранилища:
 1) forecast — прогноз числа ДТП по дням (пуассоновская регрессия) с проверкой на отложенных данных
    и сравнением с наивной базовой линией;
 2) patrol — ранжирование ячеек сетки по ожидаемому числу ДТП в заданном интервале недели/суток
    (гамма-пуассоновское сглаживание: ячейки с малой историей не получают случайных экстремальных оценок).
Оба метода описательно-прогностические и не называют результат вероятностью конкретной аварии.
"""
import datetime as dt
import math

import numpy as np
import pandas as pd
from sklearn.linear_model import PoissonRegressor

from .db import query
from .pipeline import DataError

DISCLAIMER = ("Прогноз строится по историческим рядам и не учитывает погоду, ремонты дорог, события и изменения правил. "
              "Интервал — эмпирический: он показывает разброс ошибок на отложенных данных, а не гарантию.")
WD_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def daily_series(ds: int, region: str | None = None) -> pd.Series:
    sql = "SELECT date_key, SUM(n) AS n FROM agg_day WHERE dataset_id = ?"
    params: list = [ds]
    if region:
        sql += " AND region = ?"; params.append(region)
    rows = query(sql + " GROUP BY date_key ORDER BY date_key", tuple(params))
    if not rows:
        if region:
            raise DataError(f"Для района «{region}» в этом наборе нет данных.")
        raise DataError("В хранилище нет данных по дням. Постройте хранилище (вкладка «Хранилища»).")
    idx = pd.to_datetime([str(int(r["date_key"])) for r in rows], format="%Y%m%d")
    s = pd.Series([int(r["n"]) for r in rows], index=idx, dtype=float)
    return s.reindex(pd.date_range(s.index.min(), s.index.max(), freq="D"), fill_value=0.0)


def _features(dates: pd.DatetimeIndex, t0: pd.Timestamp, span: float) -> np.ndarray:
    t = ((dates - t0).days.values / max(span, 1.0)).reshape(-1, 1)
    dow = np.eye(7)[dates.dayofweek.values]
    doy = dates.dayofyear.values / 365.25 * 2 * np.pi
    four = np.column_stack([np.sin(doy), np.cos(doy), np.sin(2 * doy), np.cos(2 * doy)])
    return np.hstack([t, dow, four])


def _naive(train: pd.Series, dates: pd.DatetimeIndex, weeks: int = 8) -> np.ndarray:
    """Базовая линия: среднее за последние 8 недель для того же дня недели."""
    tail = train.iloc[-7 * weeks:]
    by_dow = tail.groupby(tail.index.dayofweek).mean()
    return np.array([by_dow.get(d, tail.mean()) for d in dates.dayofweek])


def _metrics(y, p) -> dict:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return {"mae": round(float(np.mean(np.abs(y - p))), 2), "wape": round(float(np.abs(y - p).sum() / max(y.sum(), 1.0)), 4)}


def forecast(ds: int, region: str | None = None, horizon: int = 30, holdout: int = 90) -> dict:
    s = daily_series(ds, region)
    horizon = int(min(max(horizon, 7), 120))
    if len(s) < 120:
        raise DataError(f"Для прогноза нужно хотя бы 120 дней истории (сейчас {len(s)}).")
    holdout = min(holdout, len(s) // 3)
    train, test = s.iloc[:-holdout], s.iloc[-holdout:]
    t0, span = s.index[0], float(len(s))

    def fit(series):
        m = PoissonRegressor(alpha=1e-4, max_iter=2000)
        m.fit(_features(series.index, t0, span), series.values)
        return m

    m_bt = fit(train)
    p_model = m_bt.predict(_features(test.index, t0, span))
    p_naive = _naive(train, test.index)
    mm, mn = _metrics(test.values, p_model), _metrics(test.values, p_naive)
    chosen = "model" if mm["mae"] <= mn["mae"] else "naive"
    resid = test.values - (p_model if chosen == "model" else p_naive)
    lo_q, hi_q = np.quantile(resid, [0.1, 0.9])

    future = pd.date_range(s.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
    if chosen == "model":
        yhat = fit(s).predict(_features(future, t0, span))
    else:
        yhat = _naive(s, future)
    fc = [{"date": d.strftime("%Y-%m-%d"), "yhat": round(float(y), 1), "lo": round(max(0.0, float(y + lo_q)), 1),
           "hi": round(float(y + hi_q), 1)} for d, y in zip(future, yhat)]
    hist = s.iloc[-180:]
    bt = [{"date": d.strftime("%Y-%m-%d"), "actual": float(a), "pred": round(float(p), 1)} for d, a, p in zip(test.index, test.values, p_model)]
    return {
        "region": region, "horizon": horizon,
        "history": [{"date": d.strftime("%Y-%m-%d"), "n": float(v)} for d, v in hist.items()],
        "forecast": fc, "backtest": bt[-holdout:],
        "metrics": {"backtest_days": int(holdout), "model": mm, "naive": mn, "chosen": chosen,
                    "interval": "80% (10–90-й перцентили ошибок на отложенных данных)"},
        "summary": {"avg_daily_history": round(float(hist.mean()), 1), "avg_daily_forecast": round(float(np.mean(yhat)), 1),
                    "total_forecast": round(float(np.sum(yhat)), 0)},
        "disclaimer": DISCLAIMER,
        "method": "Пуассоновская регрессия: тренд + день недели + годовая сезонность (Фурье). Проверка — последние "
                  f"{holdout} дней, база для сравнения — среднее за 8 недель по дню недели.",
    }


def patrol(ds: int, weekday: int | None = None, part: str | None = None, region: str | None = None,
           metric: str = "all", top: int = 10, prior_weeks: float = 2.0) -> dict:
    """Ячейки с наибольшим ожидаемым числом ДТП в выбранном интервале.
    Оценка = (n + a) / (W + b): гамма-пуассоновская апостериорная средняя, W — число «таких интервалов» в истории."""
    span = query("SELECT MIN(date_key) AS a, MAX(date_key) AS b FROM agg_day WHERE dataset_id = ?", (ds,))
    if not span or span[0]["a"] is None:
        raise DataError("В хранилище нет данных. Постройте хранилище.")
    d0 = dt.datetime.strptime(str(int(span[0]["a"])), "%Y%m%d")
    d1 = dt.datetime.strptime(str(int(span[0]["b"])), "%Y%m%d")
    weeks = max(((d1 - d0).days + 1) / 7.0, 1.0)
    occ = weeks if weekday is not None else weeks * 7        # число таких интервалов в истории
    where, p = ["dataset_id = ?"], [ds]
    if weekday is not None:
        where.append("weekday = ?"); p.append(int(weekday))
    if part:
        where.append("part_of_day = ?"); p.append(part)
    if region:
        where.append("region = ?"); p.append(region)
    rows = query("SELECT ci, cj, region, SUM(n) AS n, SUM(severe) AS sev, SUM(sum_lat) AS slat, SUM(sum_lon) AS slon "
                 f"FROM agg_cell_slot WHERE {' AND '.join(where)} GROUP BY ci, cj, region", tuple(p))
    if not rows:
        return {"cells": [], "weeks": round(weeks, 1), "disclaimer": DISCLAIMER}
    cells: dict[tuple, dict] = {}
    for r in rows:
        c = cells.setdefault((int(r["ci"]), int(r["cj"])), {"n": 0, "sev": 0, "slat": 0.0, "slon": 0.0, "reg": {}})
        c["n"] += int(r["n"]); c["sev"] += int(r["sev"]); c["slat"] += float(r["slat"]); c["slon"] += float(r["slon"])
        c["reg"][r["region"]] = c["reg"].get(r["region"], 0) + int(r["n"])
    key = "sev" if metric == "severe" else "n"
    mu = float(np.mean([c[key] for c in cells.values()])) / occ            # средний уровень по ячейкам (на один интервал)
    a, b = prior_weeks * mu, prior_weeks
    out = []
    for (ci, cj), c in cells.items():
        out.append({"lat": round(c["slat"] / c["n"], 5), "lon": round(c["slon"] / c["n"], 5), "region": max(c["reg"], key=c["reg"].get),
                    "observed": c[key], "total": c["n"], "severe_share": round(c["sev"] / c["n"], 3),
                    "expected": round((c[key] + a) / (occ + b), 3), "raw_rate": round(c[key] / occ, 3)})
    out.sort(key=lambda x: -x["expected"])
    out = out[: max(1, min(top, 50))]
    for i, o in enumerate(out):
        o["rank"] = i + 1
    return {"cells": out, "weeks": round(weeks, 1), "occurrences": round(occ, 1),
            "slot": {"weekday": None if weekday is None else WD_NAMES[int(weekday)], "part": part, "region": region, "metric": metric},
            "note": ("Ожидаемое число — среднее число ДТП в такой интервал (с поправкой на малую историю). "
                     "Это очередь для внимания по прошлым данным, а не прогноз конкретной аварии; "
                     "без данных о потоке транспорта ячейки с интенсивным движением выглядят «опаснее»."),
            "disclaimer": DISCLAIMER}
