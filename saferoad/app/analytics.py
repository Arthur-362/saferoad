"""Фильтры, статистика, карта, поиск опасных участков (hotspots), экспорт."""
import csv
import io
import math
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import SEVERITY_LABELS, WEEKDAY_LABELS
from .db import get_conn, query, query_parallel

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _ints(v: str | None) -> list[int]:
    out = []
    for x in (v or "").split(","):
        x = x.strip()
        if x.lstrip("-").isdigit():
            out.append(int(x))
    return out


def _strs(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split("|") if x.strip()]


@dataclass
class Filters:
    dataset_id: int
    date_from: str | None = None
    date_to: str | None = None
    regions: list[str] = field(default_factory=list)
    weekdays: list[int] = field(default_factory=list)
    hour_from: int | None = None
    hour_to: int | None = None
    weather: list[str] = field(default_factory=list)
    severity: list[int] = field(default_factory=list)

    @classmethod
    def build(cls, dataset_id, date_from=None, date_to=None, region=None, weekday=None,
              hour_from=None, hour_to=None, weather=None, severity=None) -> "Filters":
        for d in (date_from, date_to):
            if d and not DATE_RE.match(d):
                raise ValueError("Дата должна быть в формате ГГГГ-ММ-ДД.")
        return cls(dataset_id, date_from or None, date_to or None, _strs(region), _ints(weekday),
                   hour_from, hour_to, _strs(weather), _ints(severity))

    def where(self) -> tuple[str, list]:
        c, p = ["dataset_id = ?"], [self.dataset_id]
        if self.date_from:
            c.append("date >= ?"); p.append(self.date_from)
        if self.date_to:
            c.append("date <= ?"); p.append(self.date_to)
        if self.regions:
            c.append(f"region IN ({','.join('?' * len(self.regions))})"); p += self.regions
        if self.weekdays:
            c.append(f"weekday IN ({','.join('?' * len(self.weekdays))})"); p += self.weekdays
        if self.hour_from is not None:
            c.append("acc_hour >= ?"); p.append(self.hour_from)
        if self.hour_to is not None:
            c.append("acc_hour <= ?"); p.append(self.hour_to)
        if self.weather:
            c.append(f"weather IN ({','.join('?' * len(self.weather))})"); p += self.weather
        if self.severity:
            c.append(f"severity IN ({','.join('?' * len(self.severity))})"); p += self.severity
        return " AND ".join(c), p


def _rows(conn, sql, params):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def filter_options(dataset_id: int) -> dict:
    with get_conn() as conn:
        def distinct(col):
            return [r[0] for r in conn.execute(
                f"SELECT DISTINCT {col} FROM accidents WHERE dataset_id=? AND {col} IS NOT NULL ORDER BY {col}",
                (dataset_id,))]
        period = conn.execute("SELECT MIN(date), MAX(date) FROM accidents WHERE dataset_id=?",
                              (dataset_id,)).fetchone()
        return {
            "regions": distinct("region"), "weather": distinct("weather"),
            "road_conditions": distinct("road_condition"),
            "severity": [{"value": k, "label": v} for k, v in SEVERITY_LABELS.items()],
            "weekdays": [{"value": i, "label": n} for i, n in enumerate(WEEKDAY_LABELS)],
            "period": [period[0], period[1]],
        }


def summary(f: Filters) -> dict:
    """Все агрегаты считаются в СУБД (в Python не попадает ни одной «сырой» строки)."""
    w, p = f.where()
    q = lambda sel, tail="": (f"SELECT {sel} FROM accidents WHERE {w}{tail}", tuple(p))  # noqa: E731
    jobs = [
        q("COUNT(*) AS total, SUM(casualties) AS cas, SUM(CASE WHEN severity>=2 THEN 1 ELSE 0 END) AS sev, "
          "SUM(CASE WHEN latitude IS NOT NULL THEN 1 ELSE 0 END) AS geo, COUNT(severity) AS nsev"),
        q("substr(date,1,7) AS k, COUNT(*) AS n", " GROUP BY substr(date,1,7) ORDER BY k"),
        q("weekday AS k, COUNT(*) AS n", " AND weekday IS NOT NULL GROUP BY weekday"),
        q("acc_hour AS k, COUNT(*) AS n", " AND acc_hour IS NOT NULL GROUP BY acc_hour"),
        q("severity AS k, COUNT(*) AS n", " AND severity IS NOT NULL GROUP BY severity ORDER BY severity"),
        q("region AS k, COUNT(*) AS n", " AND region IS NOT NULL GROUP BY region ORDER BY n DESC LIMIT 10"),
        q("weather AS k, COUNT(*) AS n", " AND weather IS NOT NULL GROUP BY weather ORDER BY n DESC"),
    ]
    head, timeline, wd_r, hr_r, sev, regions, weather = query_parallel(jobs)
    h = head[0]
    total = int(h["total"] or 0)
    if total == 0:
        return {"total": 0}
    wd = {int(r["k"]): int(r["n"]) for r in wd_r}
    hr = {int(r["k"]): int(r["n"]) for r in hr_r}
    return {
        "total": total,
        "casualties": int(h["cas"]) if h["cas"] is not None else None,
        "severe_share": round(int(h["sev"]) / int(h["nsev"]), 4) if h["nsev"] else None,
        "with_coordinates": int(h["geo"] or 0),
        "timeline": [{"k": r["k"], "n": int(r["n"])} for r in timeline],
        "weekday": [{"k": WEEKDAY_LABELS[i], "n": wd.get(i, 0)} for i in range(7)] if wd else [],
        "hour": [{"k": i, "n": hr.get(i, 0)} for i in range(24)] if hr else [],
        "severity": [{"k": SEVERITY_LABELS.get(int(r["k"]), str(r["k"])), "n": int(r["n"])} for r in sev],
        "regions": [{"k": r["k"], "n": int(r["n"])} for r in regions],
        "weather": [{"k": r["k"], "n": int(r["n"])} for r in weather],
    }


def _grid_sql(f: Filters, cell_deg_lat: float, cell_deg_lon: float, by_region: bool = False):
    """Сетка считается в СУБД: координаты сдвигаются в положительную область, поэтому CAST = floor."""
    w, p = f.where()
    reg = ", region" if by_region else ""
    # размеры ячеек подставляются числами (их считает само приложение): параметр внутри выражения H2 обрабатывает крайне медленно
    dla, dlo = repr(float(cell_deg_lat)), repr(float(cell_deg_lon))
    sql = (f"SELECT CAST((latitude + 90.0) / {dla} AS INTEGER) AS ci, CAST((longitude + 180.0) / {dlo} AS INTEGER) AS cj{reg}, "
           f"COUNT(*) AS n, SUM(CASE WHEN severity>=2 THEN 1 ELSE 0 END) AS sev, "
           f"SUM(CASE WHEN severity=3 THEN 1 ELSE 0 END) AS fat, AVG(latitude) AS lat, AVG(longitude) AS lon "
           f"FROM accidents WHERE {w} AND latitude IS NOT NULL GROUP BY ci, cj{reg}")
    return sql, tuple(p)


def _mean_lat(f: Filters):
    w, p = f.where()
    r = query(f"SELECT AVG(latitude) AS m, COUNT(latitude) AS n FROM accidents WHERE {w}", tuple(p))[0]
    return (float(r["m"]) if r["m"] is not None else None), int(r["n"] or 0)


def map_points(f: Filters, heat_limit: int = 30000, marker_limit: int = 1500) -> dict:
    lat0, total = _mean_lat(f)
    if not total:
        return {"available": False, "message": "Для выбранных данных нет координат — карту построить нельзя."}
    # тепловая карта: точки укрупняются до ячеек ~40 м с весом = числу ДТП (даже миллионы строк -> ≤ heat_limit точек)
    dlat = 40 / 111_320.0
    dlon = dlat / max(math.cos(math.radians(lat0)), 0.01)
    sql, params = _grid_sql(f, dlat, dlon)
    # маркеры: детерминированная выборка по младшим разрядам координаты (одинаково в SQLite и H2)
    w, p = f.where()
    mod = max(1, total // marker_limit)
    mk_sql = (f"SELECT latitude AS lat, longitude AS lon, severity, region FROM accidents WHERE {w} AND latitude IS NOT NULL "
              f"AND (ABS(CAST(longitude * 1000000 AS INTEGER)) % {mod}) = 0 LIMIT {marker_limit}")
    grid_rows, mk = query_parallel([(sql, params), (mk_sql, tuple(p))])
    cells = sorted(grid_rows, key=lambda r: -int(r["n"]))[:heat_limit]
    return {
        "available": True, "total": total, "sampled": len(cells) >= heat_limit,
        "center": [lat0, float(sum(float(r["lon"]) * int(r["n"]) for r in cells) / max(sum(int(r["n"]) for r in cells), 1))],
        "heat": [[round(float(r["lat"]), 5), round(float(r["lon"]), 5), int(r["n"])] for r in cells],
        "markers": [{"lat": round(float(r["lat"]), 5), "lon": round(float(r["lon"]), 5),
                     "severity": None if r["severity"] is None else int(r["severity"]), "region": r["region"]} for r in mk],
    }


LEVELS = {"high": "Высокая концентрация", "medium": "Средняя концентрация", "low": "Умеренная концентрация"}


def hotspots(f: Filters, cell_m: int = 500, top: int = 15, level: str | None = None) -> dict:
    """Квадратные ячейки ~cell_m метров. Рейтинг — по числу ДТП.
    Без данных о трафике это концентрация происшествий, а не риск на поездку."""
    lat0, total = _mean_lat(f)
    if not total:
        return {"available": False, "cells": [], "message": "Нет координат для поиска зон."}
    dlat = cell_m / 111_320.0
    dlon = cell_m / (111_320.0 * max(math.cos(math.radians(lat0)), 0.01))
    sql, params = _grid_sql(f, dlat, dlon, by_region=True)
    df = pd.DataFrame(query(sql, params))
    for c in ("ci", "cj", "n", "sev", "fat"):
        df[c] = pd.to_numeric(df[c]).astype(int)
    for c in ("lat", "lon"):
        df[c] = pd.to_numeric(df[c])
    # район ячейки — тот, где в ней больше всего ДТП
    df = df.sort_values("n", ascending=False)
    reg = df.groupby(["ci", "cj"])["region"].first().rename("region_top")
    cells = df.groupby(["ci", "cj"]).agg(count=("n", "sum"), severe=("sev", "sum"), fatal=("fat", "sum"),
                                         lat=("lat", "mean"), lon=("lon", "mean")).join(reg).reset_index()
    p90, p70 = cells["count"].quantile(0.90), cells["count"].quantile(0.70)
    cells["level"] = np.where(cells["count"] >= p90, "high", np.where(cells["count"] >= p70, "medium", "low"))
    cells["level_label"] = cells["level"].map(LEVELS)
    cells["severe_share"] = (cells.severe / cells["count"]).round(3)
    cells = cells.sort_values("count", ascending=False)
    if level in LEVELS:
        cells = cells[cells.level == level]
    cells = cells.head(top)
    out = [{"rank": i + 1, "lat": round(float(r.lat), 5), "lon": round(float(r.lon), 5),
            "count": int(r["count"]), "severe": int(r.severe), "fatal": int(r.fatal),
            "severe_share": float(r.severe_share), "region": r.region_top if isinstance(r.region_top, str) else None,
            "level": r.level, "level_label": r.level_label,
            "dlat": dlat, "dlon": dlon} for i, (_, r) in enumerate(cells.iterrows())]
    return {"available": True, "cell_m": cell_m, "cells": out,
            "note": "Рейтинг основан на числе происшествий в ячейке. Без данных о трафике его нельзя трактовать как риск на одну поездку или автомобиль."}


def export_csv(f: Filters) -> str:
    s = summary(f)
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(["section", "label", "count"])
    if s["total"] == 0:
        wr.writerow(["total", "all", 0])
        return buf.getvalue()
    wr.writerow(["total", "all", s["total"]])
    for sec in ("timeline", "severity", "regions", "weather"):
        for r in s[sec]:
            wr.writerow([sec, r["k"], r["n"]])
    for r in s["weekday"]:
        wr.writerow(["weekday", r["k"], r["n"]])
    for r in s["hour"]:
        wr.writerow(["hour", r["k"], r["n"]])
    hs = hotspots(f)
    for c in hs.get("cells", []):
        wr.writerow(["hotspot", f"#{c['rank']} ({c['lat']}; {c['lon']}) {c['level_label']}", c["count"]])
    return buf.getvalue()   # агрегаты без персональных данных
