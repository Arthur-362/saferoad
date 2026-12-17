"""Тесты работают на временной БД и временных папках — рабочие данные не затрагиваются."""
import pytest

from app import db, ml, pipeline


@pytest.fixture()
def tmp_env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(pipeline, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(ml, "MODEL_DIR", tmp_path / "models")
    (tmp_path / "raw").mkdir()
    (tmp_path / "models").mkdir()
    db.init_db()
    return tmp_path


@pytest.fixture(autouse=True)
def _isolate_models(tmp_path_factory, monkeypatch):
    """Модели из тестов не должны попадать в рабочую папку data/models."""
    monkeypatch.setattr(ml, "MODEL_DIR", tmp_path_factory.mktemp("models"))
