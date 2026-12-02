import socket

import pytest
import requests

import mock_boiler_api
import status
from errors import AppError


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(**kw):
    port = free_port()
    server = mock_boiler_api.start_in_thread(port=port, **kw)
    return server, f"http://127.0.0.1:{port}/status"


def test_status_ok():
    server, url = serve()
    try:
        s = status.get_status(url)
        assert {"temperature", "pressure", "state", "queried_at"} <= set(s) and s["state"] == "ON"
        assert 40 < s["temperature"] < 90
    finally:
        server.shutdown()


def test_status_timeout_shows_lookup_failed():
    server, url = serve(delay=1.5)
    try:
        with pytest.raises(AppError) as e:
            status.get_status(url, timeout=0.5)
        assert e.value.code == "E-ST-01" and "조회 실패" in e.value.message
    finally:
        server.shutdown()


def test_default_timeout_is_3_seconds():
    assert status.config.STATUS_TIMEOUT == 3.0


def test_status_api_down():
    with pytest.raises(AppError) as e:
        status.get_status(f"http://127.0.0.1:{free_port()}/status", timeout=1)
    assert e.value.code == "E-ST-01"


def test_status_http_error():
    server, url = serve(status_code=500)
    try:
        with pytest.raises(AppError) as e:
            status.get_status(url)
        assert e.value.code == "E-ST-01"
    finally:
        server.shutdown()


@pytest.mark.parametrize("payload", [{"temperature": "abc", "pressure": 1.2, "state": "ON"},
                                     {"pressure": 1.2, "state": "ON"},
                                     {"temperature": 60, "pressure": 1.2, "state": "BOOM"}])
def test_status_bad_payload(payload):
    server, url = serve(payload=payload)
    try:
        with pytest.raises(AppError) as e:
            status.get_status(url)
        assert e.value.code == "E-ST-02"
    finally:
        server.shutdown()


def ctl(**kw):
    port = free_port()
    server = mock_boiler_api.start_in_thread(port=port, **kw)
    return server, f"http://127.0.0.1:{port}"


ADMIN = {"user_id": "admin", "role": "admin"}


def admin_session():
    import auth
    return auth.new_session("admin", "admin")


@pytest.fixture
def dbp(tmp_path):
    import db
    p = tmp_path / "t.db"
    db.init_db(p)
    return p


def test_set_target_up_and_down_reflected_in_status(dbp):
    server, base = ctl()
    try:
        r = status.set_target_temperature(70, admin_session(), url=base + "/control/target-temperature", db_path=dbp)
        assert r == {"target_temperature": 70.0, "previous": 65.0}
        assert abs(status.get_status(base + "/status")["temperature"] - 70) < 1
        r = status.set_target_temperature(55, admin_session(), url=base + "/control/target-temperature", db_path=dbp)
        assert r["previous"] == 70.0
        assert abs(status.get_status(base + "/status")["temperature"] - 55) < 1
    finally:
        server.shutdown()


def test_set_target_worker_denied_and_not_sent(dbp):
    import auth
    server, base = ctl()
    try:
        with pytest.raises(AppError) as e:
            status.set_target_temperature(70, auth.new_session("worker", "worker"),
                                          url=base + "/control/target-temperature", db_path=dbp)
        assert e.value.code == "E-AUTH-04"
        assert status.get_status(base + "/status")["target_temperature"] == 65.0
    finally:
        server.shutdown()


@pytest.mark.parametrize("v", [34.9, 85.1, 200, -5, "abc", None])
def test_set_target_out_of_range_rejected(dbp, v):
    server, base = ctl()
    try:
        with pytest.raises(AppError) as e:
            status.set_target_temperature(v, admin_session(), url=base + "/control/target-temperature", db_path=dbp)
        assert e.value.code == "E-ST-04"
        assert status.get_status(base + "/status")["target_temperature"] == 65.0
    finally:
        server.shutdown()


def test_mock_server_validates_range_itself():
    server, base = ctl()
    try:
        assert requests.post(base + "/control/target-temperature", json={"target_temperature": 99}, timeout=2).status_code == 400
        assert requests.post(base + "/control/target-temperature", data="x", timeout=2).status_code == 400
        assert requests.post(base + "/status", json={}, timeout=2).status_code == 405
        assert requests.put(base + "/control/target-temperature", json={}, timeout=2).status_code == 405
    finally:
        server.shutdown()


def test_set_target_api_down_and_rejected(dbp):
    with pytest.raises(AppError) as e:
        status.set_target_temperature(70, admin_session(), url=f"http://127.0.0.1:{free_port()}/x", timeout=1, db_path=dbp)
    assert e.value.code == "E-ST-03"
    server, base = ctl(control_status=500)
    try:
        with pytest.raises(AppError) as e:
            status.set_target_temperature(70, admin_session(), url=base + "/control/target-temperature", db_path=dbp)
        assert e.value.code == "E-ST-03"
    finally:
        server.shutdown()


def test_control_is_audited(dbp):
    import db
    server, base = ctl()
    try:
        status.set_target_temperature(72, admin_session(), url=base + "/control/target-temperature", db_path=dbp)
        with pytest.raises(AppError):
            status.set_target_temperature(500, admin_session(), url=base + "/control/target-temperature", db_path=dbp)
        events = [r["event"] for r in db.recent_audit_logs(dbp)]
        assert "CONTROL_OK" in events and "CONTROL_REJECTED" in events
    finally:
        server.shutdown()


def test_get_status_never_posts():
    import inspect
    src = inspect.getsource(status.get_status)
    assert "requests.post" not in src


def test_old_audit_table_is_migrated(tmp_path):
    import sqlite3, db
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT,
        event TEXT NOT NULL CHECK (event IN ('LOGIN', 'LOGIN_FAIL', 'UPLOAD', 'DELETE')),
        user_id TEXT, detail TEXT, created_at TEXT NOT NULL);
        INSERT INTO audit_log(event,user_id,detail,created_at) VALUES ('LOGIN','a','x','2026-01-01');""")
    c.commit(); c.close()
    db.init_db(p)
    db.audit(p, "CONTROL_OK", "admin", "65 -> 70")
    assert [r["event"] for r in db.recent_audit_logs(p)].count("LOGIN") == 1
    assert len(db.recent_audit_logs(p)) == 2
