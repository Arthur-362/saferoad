"""Генератор СИНТЕТИЧЕСКОГО демонстрационного набора (Бишкек, 2022–2025).

ВАЖНО: данные придуманы для проверки работы системы и НЕ отражают реальную статистику ДТП.
Для курсового проекта замените их реальным открытым датасетом (STATS19, NHTSA, Kaggle) через экран «Импорт».
В набор намеренно добавлены «грязные» строки (дубликаты, плохие даты, неверные координаты),
чтобы показать работу очистки.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
N = int(sys.argv[1]) if len(sys.argv) > 1 else 30000
# python scripts/generate_sample_data.py 1000000 data/big/crashes_1m.csv   — большой файл для демонстрации Big Data
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "data" / "sample" / "bishkek_synthetic_crashes.csv"
rng = np.random.default_rng(42)

# условные «очаги» концентрации (широта, долгота, вес, район)
HOT = [(42.8746, 74.5990, 5, "Свердловский"), (42.8420, 74.5840, 4, "Первомайский"),
       (42.8830, 74.6420, 3, "Октябрьский"), (42.8600, 74.5200, 3, "Ленинский"),
       (42.9100, 74.5700, 2, "Ленинский"), (42.8500, 74.6200, 2, "Октябрьский")]
w = np.array([h[2] for h in HOT], float)
w /= w.sum()


def region_of(lat, lon):
    if lat >= 42.87:
        return "Ленинский" if lon < 74.59 else "Свердловский"
    return "Первомайский" if lon < 74.59 else "Октябрьский"


dates = pd.date_range("2022-01-01", "2025-12-31", freq="D")
month_w = np.array([1.1, 1.0, 0.9, 0.9, 0.95, 0.95, 1.0, 1.0, 1.0, 1.1, 1.15, 1.2])
day_p = np.array([month_w[d.month - 1] * (1.1 if d.weekday() == 4 else 1.0) *
                  (0.85 if d.weekday() == 6 else 1.0) * (1 + 0.1 * (d.year - 2022)) for d in dates])
day_p /= day_p.sum()
d_idx = rng.choice(len(dates), N, p=day_p)

hour_p = np.array([1.2, 0.8, 0.6, 0.5, 0.5, 0.7, 1.2, 2.5, 4.0, 3.2, 2.5, 2.6, 2.8, 2.7, 2.8, 3.2, 3.8, 4.6, 4.8,
                   3.8, 3.0, 2.4, 1.9, 1.5])
hour_p /= hour_p.sum()
hours = rng.choice(24, N, p=hour_p)
minutes = rng.integers(0, 60, N)

hs = rng.choice(len(HOT), N, p=w)
background = rng.random(N) < 0.35            # часть ДТП распределена по городу
lat = np.where(background, rng.normal(42.8746, 0.035, N), [HOT[i][0] for i in hs] + rng.normal(0, 0.0022, N))
lon = np.where(background, rng.normal(74.5900, 0.060, N), [HOT[i][1] for i in hs] + rng.normal(0, 0.0030, N))

months = np.array([dates[i].month for i in d_idx])
weather = []
for m in months:
    if m in (12, 1, 2):
        p = [0.45, 0.05, 0.35, 0.05, 0.10]
    elif m in (3, 4, 10, 11):
        p = [0.55, 0.30, 0.10, 0.05, 0.0]
    else:
        p = [0.78, 0.17, 0.0, 0.05, 0.0]
    weather.append(rng.choice(["Ясно", "Дождь", "Снег", "Туман", "Гололёд"], p=p))
weather = np.array(weather)
road = np.where(np.isin(weather, ["Снег", "Гололёд"]), "Снег/лёд",
                np.where(weather == "Дождь", "Мокрая", rng.choice(["Сухая", "Мокрая"], N, p=[0.93, 0.07])))
vehicles = rng.choice([1, 2, 3, 4], N, p=[0.30, 0.50, 0.15, 0.05])

# тяжесть: логит от условий (то, что модель должна «найти»)
z = (-2.0 + 1.2 * np.isin(hours, [22, 23, 0, 1, 2, 3, 4, 5]) + 0.9 * np.isin(weather, ["Снег", "Гололёд"]) +
     0.3 * (weather == "Туман") + 0.25 * (vehicles >= 3) +
     0.35 * np.isin(hs, [2, 3]) * (~background) + rng.normal(0, 0.3, N))
p_serious = 1 / (1 + np.exp(-z))
severity = np.where(rng.random(N) < p_serious, np.where(rng.random(N) < 0.12, 3, 2), 1)
casualties = np.where(severity == 1, rng.choice([0, 1, 2], N, p=[0.5, 0.4, 0.1]),
                      np.where(severity == 2, rng.choice([1, 2, 3], N, p=[0.6, 0.3, 0.1]),
                               rng.choice([1, 2, 4], N, p=[0.6, 0.3, 0.1])))

df = pd.DataFrame({
    "id": [f"KG-{dates[d_idx[i]].year}-{i:06d}" for i in range(N)],
    "date": [dates[i].strftime("%Y-%m-%d") for i in d_idx],
    "time": [f"{h:02d}:{m:02d}" for h, m in zip(hours, minutes)],
    "latitude": np.round(lat, 6), "longitude": np.round(lon, 6),
    "region": [region_of(a, b) for a, b in zip(lat, lon)],
    "weather": weather, "road_condition": road,
    "severity": severity, "vehicles": vehicles, "casualties": casualties,
})
df = df.sort_values(["date", "time"]).reset_index(drop=True)

# --- «грязные» строки для демонстрации очистки ---
dirty = df.copy()
idx = rng.choice(len(dirty), max(N // 100, 3), replace=False)
dirty = pd.concat([dirty, dirty.iloc[idx]], ignore_index=True)                      # дубликаты
dirty.loc[rng.choice(len(dirty), max(N // 250, 2), replace=False), "date"] = "не дата"           # плохие даты
bad_c = rng.choice(len(dirty), max(N // 200, 4), replace=False)
dirty.loc[bad_c[:len(bad_c)//2], ["latitude", "longitude"]] = [0, 0]                           # координаты 0,0
dirty.loc[bad_c[len(bad_c)//2:], "latitude"] = 999                                             # вне диапазона
dirty.loc[rng.choice(len(dirty), max(N // 300, 2), replace=False), "vehicles"] = -1             # отрицательные
dirty.loc[rng.choice(len(dirty), max(N // 75, 2), replace=False), "weather"] = ""              # пропуски

OUT.parent.mkdir(parents=True, exist_ok=True)
dirty.to_csv(OUT, index=False, encoding="utf-8")
print(f"Сохранено {len(dirty)} строк -> {OUT}")
