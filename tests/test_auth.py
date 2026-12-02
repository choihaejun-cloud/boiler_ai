from datetime import timedelta

import pytest

import auth
import db
from errors import AppError


def test_login_ok_and_role(env):
    s = auth.login(env.db_path, "admin", "admin-pass")
    assert s["role"] == "admin" and s["user_id"] == "admin"
    assert db.recent_audit_logs(env.db_path)[0]["event"] == "LOGIN"


def test_wrong_password_does_not_reveal_which_field(env):
    with pytest.raises(AppError) as a:
        auth.login(env.db_path, "admin", "wrong")
    with pytest.raises(AppError) as b:
        auth.login(env.db_path, "nobody", "wrong")
    assert a.value.code == b.value.code == "E-AUTH-01"
    assert a.value.message == b.value.message


def test_lock_after_5_failures_and_unlock_after_5_minutes(env):
    t0 = db.utcnow()
    for _ in range(5):
        with pytest.raises(AppError) as e:
            auth.login(env.db_path, "worker", "bad", now=t0)
        assert e.value.code == "E-AUTH-01"
    # 잠금 중에는 올바른 비밀번호도 거부
    with pytest.raises(AppError) as e:
        auth.login(env.db_path, "worker", "worker-pass", now=t0 + timedelta(minutes=4))
    assert e.value.code == "E-AUTH-02"
    # 5분이 지나면 로그인 가능
    s = auth.login(env.db_path, "worker", "worker-pass", now=t0 + timedelta(minutes=5, seconds=1))
    assert s["role"] == "worker"
    assert db.get_user(env.db_path, "worker")["fail_count"] == 0


def test_fail_count_resets_after_success(env):
    for _ in range(3):
        with pytest.raises(AppError):
            auth.login(env.db_path, "worker", "bad")
    auth.login(env.db_path, "worker", "worker-pass")
    for _ in range(4):  # 다시 4번 실패해도 잠기지 않는다
        with pytest.raises(AppError) as e:
            auth.login(env.db_path, "worker", "bad")
        assert e.value.code == "E-AUTH-01"


def test_session_expires_after_30_minutes():
    t0 = db.utcnow()
    s = auth.new_session("worker", "worker", now=t0)
    auth.require_login(s, now=t0 + timedelta(minutes=29), refresh=False)
    with pytest.raises(AppError) as e:
        auth.require_login(s, now=t0 + timedelta(minutes=31), refresh=False)
    assert e.value.code == "E-AUTH-03"


def test_activity_extends_session():
    t0 = db.utcnow()
    s = auth.new_session("worker", "worker", now=t0)
    auth.require_login(s, now=t0 + timedelta(minutes=25))      # 25분 시점에 활동 → 55분까지 연장
    auth.require_login(s, now=t0 + timedelta(minutes=50), refresh=False)


def test_no_session_is_rejected():
    with pytest.raises(AppError) as e:
        auth.require_login(None)
    assert e.value.code == "E-AUTH-03"


def test_worker_cannot_use_admin_functions(worker_session):
    with pytest.raises(AppError) as e:
        auth.require_login(worker_session, role="admin")
    assert e.value.code == "E-AUTH-04"


def test_password_is_stored_hashed(env):
    h = db.get_user(env.db_path, "admin")["password_hash"]
    assert h.startswith("$2") and "admin-pass" not in h
