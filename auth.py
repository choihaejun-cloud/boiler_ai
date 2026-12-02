"""인증·권한·세션 (bcrypt, 5회 실패 시 5분 잠금, 세션 30분)."""
from datetime import timedelta

import bcrypt

import config
import db
from errors import AppError

# 존재하지 않는 ID도 같은 시간이 걸리도록 비교용 더미 해시를 쓴다.
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def _check(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:
        return False


def login(db_path, user_id: str, password: str, now=None) -> dict:
    """성공하면 세션 dict를 돌려주고, 실패하면 AppError(E-AUTH-01/02)."""
    now = now or db.utcnow()
    user = db.get_user(db_path, user_id)

    if user is None:
        bcrypt.checkpw(password.encode("utf-8"), _DUMMY_HASH)
        db.audit(db_path, "LOGIN_FAIL", user_id, "unknown user")
        raise AppError("E-AUTH-01")

    locked_until = db.parse(user["locked_until"])
    fail_count = user["fail_count"]
    if locked_until is not None:
        if now < locked_until:
            db.audit(db_path, "LOGIN_FAIL", user_id, "locked")
            raise AppError("E-AUTH-02")
        # 잠금 시간이 지났으면 실패 횟수를 초기화한다.
        fail_count = 0
        db.set_login_state(db_path, user_id, 0, None)

    if _check(password, user["password_hash"]):
        db.set_login_state(db_path, user_id, 0, None)
        db.audit(db_path, "LOGIN", user_id, user["role"])
        return new_session(user_id, user["role"], now)

    fail_count += 1
    if fail_count >= config.MAX_FAILS:
        db.set_login_state(db_path, user_id, fail_count, now + timedelta(minutes=config.LOCK_MINUTES))
        db.audit(db_path, "LOGIN_FAIL", user_id, f"fail {fail_count}, locked")
    else:
        db.set_login_state(db_path, user_id, fail_count, None)
        db.audit(db_path, "LOGIN_FAIL", user_id, f"fail {fail_count}")
    raise AppError("E-AUTH-01")


def new_session(user_id, role, now=None) -> dict:
    now = now or db.utcnow()
    return {"user_id": user_id, "role": role, "expires_at": now + timedelta(minutes=config.SESSION_MINUTES)}


def require_login(session, role=None, now=None, refresh=True) -> dict:
    """세션이 없거나 만료되면 E-AUTH-03, 역할이 맞지 않으면 E-AUTH-04."""
    now = now or db.utcnow()
    if not session or session.get("expires_at") is None or now >= session["expires_at"]:
        raise AppError("E-AUTH-03")
    if role is not None and session.get("role") != role:
        raise AppError("E-AUTH-04")
    if refresh:  # 활동이 있으면 30분을 다시 센다
        session["expires_at"] = now + timedelta(minutes=config.SESSION_MINUTES)
    return session
