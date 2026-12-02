"""설비 API 호출. 상태 조회(GET)와, 관리자가 직접 요청한 목표 온도 설정(POST)만 한다.
값이 이상해도 프로그램이 스스로 제어하지는 않는다. 채팅 질문으로는 제어하지 않는다."""
import requests

import auth
import config
import db
from errors import AppError

VALID_STATES = {"ON", "OFF", "ERROR"}


def get_status(url=config.STATUS_URL, timeout=config.STATUS_TIMEOUT):
    """GET 요청만 보낸다. 실패하면 E-ST-01(연결·타임아웃) 또는 E-ST-02(형식 오류)."""
    try:
        r = requests.get(url, timeout=timeout)
        r.raise_for_status()
    except requests.RequestException as e:
        raise AppError("E-ST-01", str(e)) from e
    try:
        data = r.json()
        result = {
            "temperature": float(data["temperature"]),
            "pressure": float(data["pressure"]),
            "state": str(data["state"]).upper(),
            "queried_at": str(data.get("queried_at", "")),
        }
        if "target_temperature" in data:
            result["target_temperature"] = float(data["target_temperature"])
    except (ValueError, KeyError, TypeError) as e:
        raise AppError("E-ST-02", str(e)) from e
    if result["state"] not in VALID_STATES:
        raise AppError("E-ST-02", f"state={result['state']}")
    return result


def set_target_temperature(value, session, url=config.CONTROL_URL, timeout=config.STATUS_TIMEOUT, db_path=None):
    """목표 온도 설정. 관리자만 가능, 30~80 ℃ 범위, 결과는 audit_log에 남긴다.
    E-AUTH-04(권한), E-ST-04(범위), E-ST-03(연결 실패·거부)."""
    db_path = db_path or config.DB_PATH
    user = session.get("user_id") if session else None
    try:
        auth.require_login(session, role="admin")
    except AppError:
        db.audit(db_path, "CONTROL_DENIED", user, f"target={value}")
        raise
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise AppError("E-ST-04", str(value))
    if not config.TARGET_MIN <= value <= config.TARGET_MAX:
        db.audit(db_path, "CONTROL_REJECTED", user, f"target={value} out of range")
        raise AppError("E-ST-04", str(value))
    try:
        r = requests.post(url, json={"target_temperature": value}, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        result = {"target_temperature": float(data["target_temperature"]), "previous": float(data["previous"])}
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        db.audit(db_path, "CONTROL_FAIL", user, f"target={value} {e}")
        raise AppError("E-ST-03", str(e)) from e
    db.audit(db_path, "CONTROL_OK", user, f"{result['previous']} -> {result['target_temperature']}")
    return result
