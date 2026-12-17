"""Построить/перестроить хранилище данных для набора.   python -m bigdata.build_dwh [--dataset-id N]"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SAFEROAD_BACKEND"] = "h2"

from app import db, dwh  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", type=int)
    a = ap.parse_args()
    ds = a.dataset_id or int(db.query("SELECT MAX(id) AS m FROM datasets")[0]["m"])
    print(json.dumps(dwh.build(ds), ensure_ascii=False, indent=2))
