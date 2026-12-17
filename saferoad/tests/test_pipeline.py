import numpy as np
import pandas as pd
import pytest

from app import analytics, ml, pipeline
from app.pipeline import DataError, clean, read_csv_bytes, validate_upload

CSV = """id,date,time,latitude,longitude,region,weather,severity,vehicles
1,2024-01-05,08:30,42.87,74.59,A,Ясно,1,2
1,2024-01-05,08:30,42.87,74.59,A,Ясно,1,2
2,не дата,09:00,42.87,74.59,A,Ясно,2,1
3,2024-02-10,23:15,0,0,B,Снег,3,-4
4,2024-02-11,,999,74.6,B,,2,3
"""


def test_clean_rules():
    df, rep = clean(read_csv_bytes(CSV.encode()))
    assert rep["rows_in"] == 5
    assert rep["removed"]["invalid_date"] == 1
    assert rep["removed"]["duplicates"] == 1
    assert rep["rows_out"] == 3
    assert rep["coords_invalid"] == 2                        # (0,0) и 999
    assert df["latitude"].isna().sum() == 2                  # записи сохранены без координат
    assert df.loc[df["id"] == "3", "vehicles"].isna().all()  # отрицательное -> пусто
    assert df.loc[df["id"] == "4", "weather"].isna().all()   # пропуск не выдумывается


def test_clean_is_reproducible():
    a, ra = clean(read_csv_bytes(CSV.encode()))
    b, rb = clean(read_csv_bytes(CSV.encode()))
    pd.testing.assert_frame_equal(a, b)
    assert ra["rows_out"] == rb["rows_out"]


def test_missing_required_column():
    with pytest.raises(DataError, match="обязательные"):
        clean(read_csv_bytes(b"id,lat\n1,2\n"))


def test_upload_validation():
    with pytest.raises(DataError, match="Неподдерживаемый"):
        validate_upload("a.xlsx", b"x")
    with pytest.raises(DataError, match="пустой"):
        validate_upload("a.csv", b"   ")


def test_stats19_severity_is_inverted():
    raw = "Accident_Index,Date,Accident_Severity\nA,05/01/2024,1\nB,06/01/2024,3\n"
    df, _ = clean(read_csv_bytes(raw.encode()))
    assert dict(zip(df["id"], df["severity"])) == {"A": 3, "B": 1}  # 1=Fatal -> 3
    assert df["date"].tolist() == ["2024-01-05", "2024-01-06"]       # день-первым


def test_import_filters_and_reprocess(tmp_env):
    ds = pipeline.import_file("t.csv", CSV.encode(), "test")["dataset_id"]
    assert analytics.summary(analytics.Filters.build(ds))["total"] == 3
    assert analytics.summary(analytics.Filters.build(ds, region="B"))["total"] == 2
    assert analytics.summary(analytics.Filters.build(ds, date_from="2030-01-01"))["total"] == 0
    pipeline.reprocess(ds)
    assert analytics.summary(analytics.Filters.build(ds))["total"] == 3   # повтор даёт тот же результат


def test_failed_import_keeps_old_data(tmp_env):
    ds = pipeline.import_file("t.csv", CSV.encode(), "test")["dataset_id"]
    with pytest.raises(DataError):
        pipeline.import_file("bad.csv", b"x,y\n1,2\n", "")
    assert analytics.summary(analytics.Filters.build(ds))["total"] == 3


def test_no_coordinates_no_map(tmp_env):
    ds = pipeline.import_file("t.csv", b"date,severity\n2024-01-01,1\n2024-01-02,2\n", "")["dataset_id"]
    assert analytics.hotspots(analytics.Filters.build(ds))["available"] is False
    assert analytics.map_points(analytics.Filters.build(ds))["available"] is False


def test_ml_time_split_and_baseline(tmp_env):
    rng = np.random.default_rng(0)
    n = 1200
    dates = pd.date_range("2023-01-01", periods=n, freq="6h")
    sev = np.where(rng.random(n) < np.where(dates.hour < 6, 0.5, 0.1), 2, 1)
    df = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "time": dates.strftime("%H:%M"),
                       "severity": sev, "vehicles": 2, "weather": "Ясно", "region": "A"})
    ds = pipeline.import_file("m.csv", df.to_csv(index=False).encode(), "")["dataset_id"]
    m = ml.train(ds)
    assert m["train_period"][1] <= m["test_period"][0]            # будущее не попадает в обучение
    assert m["baseline"]["f1"] == 0.0 and m["model"]["f1"] > 0
    night = ml.predict(ds, {"hour": 0, "weekday": 1, "month": 1, "vehicles": 2})
    day = ml.predict(ds, {"hour": 12, "weekday": 1, "month": 1, "vehicles": 2})
    assert night["score"] > day["score"]


def test_ml_refuses_tiny_data(tmp_env):
    ds = pipeline.import_file("s.csv", b"date,severity\n2024-01-01,1\n2024-01-02,2\n", "")["dataset_id"]
    with pytest.raises(DataError):
        ml.train(ds)


def test_ml_retrains_on_sklearn_version_mismatch(tmp_env):
    import json
    import sklearn

    rng = np.random.default_rng(1)
    n = 400
    dates = pd.date_range("2023-01-01", periods=n, freq="12h")
    sev = np.where(rng.random(n) < 0.3, 2, 1)
    df = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "time": dates.strftime("%H:%M"),
                       "severity": sev, "vehicles": 2, "weather": "Ясно", "region": "A"})
    ds = pipeline.import_file("v.csv", df.to_csv(index=False).encode(), "")["dataset_id"]
    ml.train(ds)
    assert not ml.needs_retrain(ds)
    _, jp = ml._paths(ds)
    meta = json.loads(jp.read_text(encoding="utf-8"))
    meta["sklearn_version"] = "0.0.0"
    jp.write_text(json.dumps(meta), encoding="utf-8")
    assert ml.needs_retrain(ds)
    res = ml.predict(ds, {"hour": 12, "weekday": 1, "month": 1, "vehicles": 2})
    assert "score" in res
    assert not ml.needs_retrain(ds)
    assert ml.get_metrics(ds)["sklearn_version"] == sklearn.__version__
