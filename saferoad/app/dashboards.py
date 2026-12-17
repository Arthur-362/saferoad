"""Дашборды: все показатели берутся из агрегатов хранилища (agg_*), поэтому открываются мгновенно."""
from . import db
from .db import query, query_parallel

NIGHT = "Ночь"


def _w(ds, y0, y1, region, ycol="d_year"):
    c, p = ["dataset_id = ?"], [ds]
    if y0 is not None:
        c.append(f"{ycol} >= ?"); p.append(y0)
    if y1 is not None:
        c.append(f"{ycol} <= ?"); p.append(y1)
    if region:
        c.append("region = ?"); p.append(region)
    return " AND ".join(c), tuple(p)


def _part(h: int) -> str:
    return "Неизвестно" if h < 0 else "Ночь" if h < 6 else "Утро" if h < 12 else "День" if h < 18 else "Вечер"


def dashboard(ds: int, y0=None, y1=None, region=None) -> dict:
    w, p = _w(ds, y0, y1, region)
    jobs = [
        (f"SELECT COALESCE(SUM(n),0) AS total, COALESCE(SUM(CASE WHEN severity_key>=2 THEN n ELSE 0 END),0) AS severe, "
         f"COALESCE(SUM(CASE WHEN severity_key=3 THEN n ELSE 0 END),0) AS fatal, COALESCE(SUM(casualties),0) AS cas FROM agg_month WHERE {w}", p),
        (f"SELECT d_year, d_month, severity_key, SUM(n) AS n FROM agg_month WHERE {w} GROUP BY d_year, d_month, severity_key ORDER BY d_year, d_month", p),
        (f"SELECT weekday, hour_key, SUM(n) AS n, SUM(CASE WHEN severity_key>=2 THEN n ELSE 0 END) AS severe FROM agg_wd_hour WHERE {w} GROUP BY weekday, hour_key", p),
        (f"SELECT weather, severity_key, SUM(n) AS n FROM agg_weather WHERE {w} GROUP BY weather, severity_key", p),
        (f"SELECT region, SUM(n) AS n, SUM(CASE WHEN severity_key>=2 THEN n ELSE 0 END) AS severe, SUM(casualties) AS cas "
         f"FROM agg_month WHERE {w} GROUP BY region ORDER BY n DESC LIMIT 12", p),
        (f"SELECT ci, cj, region, SUM(n) AS n, SUM(CASE WHEN severity_key>=2 THEN n ELSE 0 END) AS severe, "
         f"SUM(sum_lat) AS slat, SUM(sum_lon) AS slon FROM agg_cell WHERE {w} GROUP BY ci, cj, region ORDER BY n DESC LIMIT 300", p),
        ("SELECT DISTINCT d_year AS y FROM agg_month WHERE dataset_id = ? ORDER BY d_year", (ds,)),
        ("SELECT DISTINCT region AS r FROM agg_month WHERE dataset_id = ? ORDER BY region", (ds,)),
        ("SELECT built_at, fact_rows, cell_m FROM dwh_meta WHERE dataset_id = ?", (ds,)),
    ]
    kpi, monthly, wdh, weather, regions, cells, years, regs, meta = query_parallel(jobs)
    k = kpi[0]
    total = int(k["total"] or 0)
    out = {
        "meta": {**(meta[0] if meta else {}), "years": [int(r["y"]) for r in years], "regions": [r["r"] for r in regs]},
        "kpi": {"total": total, "severe": int(k["severe"]), "fatal": int(k["fatal"]), "casualties": int(k["cas"]),
                "severe_share": round(int(k["severe"]) / total, 4) if total else None},
        "monthly": [{"year": int(r["d_year"]), "month": int(r["d_month"]), "sev": int(r["severity_key"]), "n": int(r["n"])} for r in monthly],
        "heat": [{"weekday": int(r["weekday"]), "hour": int(r["hour_key"]), "n": int(r["n"]), "severe": int(r["severe"])} for r in wdh],
        "weather": [{"weather": r["weather"], "sev": int(r["severity_key"]), "n": int(r["n"])} for r in weather],
        "regions": [{"region": r["region"], "n": int(r["n"]), "severe": int(r["severe"]), "casualties": int(r["cas"] or 0)} for r in regions],
    }
    # зоны: ячейка может попасть в несколько строк (по районам) — объединяем
    zones: dict[tuple, dict] = {}
    for r in cells:
        z = zones.setdefault((int(r["ci"]), int(r["cj"])), {"n": 0, "severe": 0, "slat": 0.0, "slon": 0.0, "reg": {}})
        z["n"] += int(r["n"]); z["severe"] += int(r["severe"]); z["slat"] += float(r["slat"]); z["slon"] += float(r["slon"])
        z["reg"][r["region"]] = z["reg"].get(r["region"], 0) + int(r["n"])
    top = sorted(zones.items(), key=lambda kv: -kv[1]["n"])[:10]
    out["zones"] = [{"rank": i + 1, "lat": round(z["slat"] / z["n"], 5), "lon": round(z["slon"] / z["n"], 5), "n": z["n"], "severe": z["severe"],
                     "severe_share": round(z["severe"] / z["n"], 3), "region": max(z["reg"], key=z["reg"].get)}
                    for i, (_, z) in enumerate(top)]
    parts: dict[str, dict] = {}
    for r in out["heat"]:
        q = parts.setdefault(_part(r["hour"]), {"part": _part(r["hour"]), "n": 0, "severe": 0})
        q["n"] += r["n"]; q["severe"] += r["severe"]
    out["parts"] = list(parts.values())
    out["insights"] = insights(out)
    return out


def insights(d: dict) -> list[str]:
    """Автоматические выводы по показателям (правила, без ИИ-модели). Формулировки — только описательные."""
    res: list[str] = []
    k = d["kpi"]
    if not k["total"]:
        return ["Для выбранных фильтров данных нет."]
    names = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
    byh: dict[int, int] = {}
    byw: dict[int, int] = {}
    for r in d["heat"]:
        if r["hour"] >= 0:
            byh[r["hour"]] = byh.get(r["hour"], 0) + r["n"]
        byw[r["weekday"]] = byw.get(r["weekday"], 0) + r["n"]
    if byh:
        h = max(byh, key=byh.get)
        res.append(f"Больше всего ДТП приходится на {h}:00–{h}:59 ({byh[h] / k['total'] * 100:.1f}% всех происшествий).")
    if byw:
        w = max(byw, key=byw.get)
        res.append(f"Самый «загруженный» день недели — {names[w]} ({byw[w]:,} ДТП).".replace(",", " "))
    parts = {p["part"]: p for p in d["parts"]}
    if NIGHT in parts and parts[NIGHT]["n"] and k["severe_share"]:
        ns = parts[NIGHT]["severe"] / parts[NIGHT]["n"]
        res.append(f"Ночью доля тяжёлых и смертельных ДТП — {ns * 100:.1f}% против {k['severe_share'] * 100:.1f}% в среднем "
                   f"(в {ns / k['severe_share']:.1f} раза {'выше' if ns > k['severe_share'] else 'ниже'}); при этом ночью происходит {parts[NIGHT]['n'] / k['total'] * 100:.0f}% ДТП.")
    wsev: dict[str, list] = {}
    for r in d["weather"]:
        a = wsev.setdefault(r["weather"], [0, 0])
        a[0] += r["n"]; a[1] += r["n"] if r["sev"] >= 2 else 0
    cand = {w: v[1] / v[0] for w, v in wsev.items() if v[0] >= 30}
    if len(cand) > 1:
        w = max(cand, key=cand.get)
        res.append(f"Выше всего доля тяжёлых ДТП при погоде «{w}»: {cand[w] * 100:.1f}% (в среднем {k['severe_share'] * 100:.1f}%).")
    if d["zones"]:
        z = d["zones"][0]
        res.append(f"Самая насыщенная ячейка сетки ~500 м находится в районе «{z['region']}» ({z['lat']}, {z['lon']}): {z['n']:,} ДТП.".replace(",", " "))
    res.append("Это описание исторических данных. Без данных о потоке транспорта число ДТП нельзя читать как риск на одну поездку.")
    return res
