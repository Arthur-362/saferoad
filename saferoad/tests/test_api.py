from fastapi.testclient import TestClient

import app.main as m
from app import auth

CSV = b"date,latitude,longitude,severity\n2024-01-01,42.87,74.59,1\n2024-01-02,42.87,74.59,2\n"


def _login(c):
    r = c.post("/api/auth/login", json={"username": auth.ADMIN_USER, "password": auth.admin_password()})
    assert r.status_code == 200


def test_viewer_flow_and_admin_upload(tmp_env, monkeypatch):
    monkeypatch.setattr(m, "SAMPLE_CSV", tmp_env / "none.csv")       # без автозагрузки демо-набора
    monkeypatch.setenv("AUTO_TRAIN", "0")
    with TestClient(m.app) as c:
        assert c.get("/api/summary").status_code == 404               # данных нет — понятное сообщение
        _login(c)
        r = c.post("/api/admin/upload", files={"file": ("a.txt", b"x", "text/plain")})
        assert r.status_code == 400 and "Неподдерживаемый" in r.json()["detail"]
        assert c.post("/api/admin/upload", files={"file": ("a.csv", b"", "text/csv")}).status_code == 400
        assert c.post("/api/admin/upload", files={"file": ("ok.csv", CSV, "text/csv")}).status_code == 200
        c.cookies.clear()                                             # дальше — обычный посетитель
        assert c.get("/api/summary").json()["total"] == 2
        assert c.get("/api/summary?date_from=bad").status_code == 400
        assert c.get("/api/summary?date_from=2031-01-01").json() == {"total": 0}
        assert "section,label,count" in c.get("/api/export/summary.csv").text
        assert c.get("/api/map").json()["available"] is True
        assert c.get("/api/dataset").json()["available"] is True
        assert c.post("/api/ml/predict", json={"hour": 1}).status_code == 400  # модель не обучена


ADMIN_GET = ["/api/admin/overview", "/api/admin/logs", "/api/admin/datasets", "/api/admin/dwh/status", "/api/admin/adhoc/schema",
             "/api/admin/ml/metrics", "/api/admin/cassandra/status"]
ADMIN_POST = ["/api/admin/upload", "/api/admin/ml/train", "/api/admin/dwh/build", "/api/admin/adhoc", "/api/admin/cassandra/load"]


def test_admin_api_closed_for_visitors(tmp_env, monkeypatch):
    monkeypatch.setattr(m, "SAMPLE_CSV", tmp_env / "none.csv")
    with TestClient(m.app) as c:
        for p in ADMIN_GET:
            assert c.get(p).status_code == 401, p
        for p in ADMIN_POST:
            assert c.post(p, json={}).status_code == 401, p
        assert c.get("/admin-assets/console.js").status_code == 401
        assert c.get("/api/auth/me").json() == {"admin": False}
        page = c.get("/admin").text                                   # посетитель видит только форму входа
        assert "Вход для администратора" in page and "console.js" not in page and "Ad hoc" not in page
        index = c.get("/").text + c.get("/static/app.js").text
        for secret in ("/api/admin", "Ad hoc SQL", "console.js", "Cassandra"):
            assert secret not in index, secret


def test_login_logout_and_admin_page(tmp_env, monkeypatch):
    monkeypatch.setattr(m, "SAMPLE_CSV", tmp_env / "none.csv")
    with TestClient(m.app) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
        _login(c)
        assert c.get("/api/auth/me").json() == {"admin": True}
        assert "console.js" in c.get("/admin").text
        assert c.get("/admin-assets/console.js").status_code == 200
        assert c.get("/admin-assets/../app.js").status_code in (404, 422)
        assert c.get("/api/admin/overview").status_code == 200
        c.post("/api/auth/logout")
        assert c.get("/api/admin/overview").status_code == 401


def test_forged_and_expired_tokens_rejected():
    tok = auth.make_token("admin")
    assert auth.read_token(tok) == "admin"
    assert auth.read_token(tok[:-2] + "xx") is None
    assert auth.read_token("abc.def") is None and auth.read_token(None) is None


def test_bruteforce_lock(tmp_env, monkeypatch):
    monkeypatch.setattr(m, "SAMPLE_CSV", tmp_env / "none.csv")
    auth._fails.clear()
    with TestClient(m.app) as c:
        codes = [c.post("/api/auth/login", json={"username": "admin", "password": f"bad{i}"}).status_code for i in range(7)]
        assert codes[:5] == [401] * 5 and codes[5] == 429
    auth._fails.clear()
