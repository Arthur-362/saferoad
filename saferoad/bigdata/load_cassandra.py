"""Загрузка набора из H2 в Cassandra.   python -m bigdata.load_cassandra [--dataset-id N]"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SAFEROAD_BACKEND"] = "h2"

from app import cassandra_store, db  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", type=int)
    a = ap.parse_args()
    ds = a.dataset_id or int(db.query("SELECT MAX(id) AS m FROM datasets")[0]["m"])
    try:
        print(cassandra_store.load(ds))
    except cassandra_store.CassandraUnavailable as e:
        print("ОШИБКА:", e)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
