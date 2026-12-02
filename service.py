"""질의응답 처리 흐름 handle_question (설계서 그림 5): 검증 → 검색 → 생성 → V1~V5 → 재생성 → 안전 응답 → 로그."""
import time
from dataclasses import dataclass

import auth
import config
import control
import db
import llm_client
import rag
import status
import validators
from errors import AppError, MESSAGES

NUMERIC_NOTICE = "※ 수치가 포함되어 있습니다. 원문을 확인하세요."


@dataclass
class Context:
    """앱이 공유하는 객체 묶음. 테스트에서는 가짜 llm/embedder를 넣는다."""
    db_path: object
    store: object
    embedder: object
    llm: object
    top_k: int = config.TOP_K
    max_distance: float = config.MAX_DISTANCE
    status_url: str = config.STATUS_URL
    control_url: str = config.CONTROL_URL


def _sources(hits):
    return [{"n": i, "doc_name": h["doc_name"], "page": h["page"], "text": h["text"], "distance": round(h["distance"], 4)}
            for i, h in enumerate(hits, start=1)]


def handle_question(ctx: Context, session, question, history=None):
    """반환: {answer, sources, grounded, code, failures, response_ms}. 인증·입력·AI 서버 오류는 AppError."""
    started = time.perf_counter()
    session = auth.require_login(session)                    # E-AUTH-03
    q = validators.check_question(question)                  # E-QA-01
    ctx.llm.ensure_ready()                                   # E-QA-02 / E-QA-03

    hits = rag.search(q, ctx.store, ctx.embedder, ctx.top_k, ctx.max_distance)
    if not hits:                                             # 근거 없음: LLM을 호출하지 않는다
        result = {"answer": MESSAGES["E-QA-04"], "sources": [], "grounded": False, "code": "E-QA-04", "failures": {}}
        return _finish(ctx, session, q, result, started)

    answer = ctx.llm.chat(llm_client.build_messages(q, hits, history))
    check = validators.validate_answer(answer, hits, q)
    failures = dict(check.failures)
    if not check.passed:                                     # 1회 재생성
        note = "; ".join(f"{k} {v}" for k, v in check.failures.items())
        answer = ctx.llm.chat(llm_client.build_messages(q, hits, history, retry_note=note))
        check = validators.validate_answer(answer, hits, q)
        failures = dict(check.failures)

    if not check.passed:                                     # 재실패: 안전 응답
        result = {"answer": MESSAGES["E-QA-05"], "sources": _sources(hits), "grounded": False,
                  "code": "E-QA-05", "failures": failures}
        return _finish(ctx, session, q, result, started)

    if validators.is_refusal(answer):                        # 모델이 "문서에 없다"고 한 경우: 근거 있는 답변으로 세지 않는다
        result = {"answer": MESSAGES["E-QA-04"], "sources": [], "grounded": False, "code": "E-QA-04", "failures": {}}
        return _finish(ctx, session, q, result, started)

    if validators.has_number(answer):
        answer = f"{answer}\n\n{NUMERIC_NOTICE}"
    result = {"answer": answer, "sources": _sources(hits), "grounded": True, "code": None, "failures": {}}
    return _finish(ctx, session, q, result, started)


def _finish(ctx, session, q, result, started):
    result["response_ms"] = int((time.perf_counter() - started) * 1000)
    db.save_chat(ctx.db_path, session["user_id"], q, result["answer"], result["sources"],
                 result["grounded"], result["response_ms"])
    return result


# ---------------------------------------------------------------- 채팅 제어
CONFIRM_SECONDS = 120


def _control_reply(ctx, session, q, answer, started, kind, pending=None, code=None):
    result = {"answer": answer, "sources": [], "grounded": False, "code": code, "failures": {},
              "kind": kind, "pending": pending}
    return _finish(ctx, session, q, result, started)


def handle_message(ctx: Context, session, question, history=None):
    """채팅 입력의 진입점. 제어 요청이면 AI 모델을 거치지 않고 규칙으로 처리하고, 아니면 매뉴얼 질의응답.

    제어는 바로 실행하지 않는다. 관리자에게 '변경 확인' 요청(kind=control_pending)만 돌려주고,
    실제 실행은 confirm_control이 한다. 일반 사용자는 제어 요청이 거부된다(E-AUTH-04).
    """
    started = time.perf_counter()
    session = auth.require_login(session)
    q = validators.check_question(question)
    intent = control.parse(q)
    if intent is None:
        result = handle_question(ctx, session, q, history)
        result["kind"] = "qa"
        result["pending"] = None
        return result

    user = session["user_id"]
    if session["role"] != "admin":
        db.audit(ctx.db_path, "CONTROL_DENIED", user, f"chat: {q[:80]}")
        return _control_reply(ctx, session, q, f"[E-AUTH-04] {MESSAGES['E-AUTH-04']} 설비 제어는 관리자만 할 수 있습니다.",
                              started, "control_denied", code="E-AUTH-04")
    kind = intent["intent"]
    if kind == "unsupported":
        return _control_reply(ctx, session, q, "채팅으로는 난방수 목표 온도 설정만 할 수 있습니다. "
                              "예: '난방수 온도를 60도로 설정해줘', '온도 2도 올려줘'. 방별 제어, 전원, 예약, 외출은 지원하지 않습니다.",
                              started, "control_unsupported")
    if kind == "need_value":
        return _control_reply(ctx, session, q, "몇 도로 바꿀지 숫자로 말씀해 주세요. 예: '온도 2도 올려줘', '60도로 설정해줘'.",
                              started, "control_need_value")

    previous = None
    if kind == "adjust":
        cur = status.get_status(ctx.status_url)          # E-ST-01 / E-ST-02
        if "target_temperature" not in cur:
            return _control_reply(ctx, session, q, "현재 목표 온도를 알 수 없습니다. 몇 도로 설정할지 직접 말씀해 주세요.",
                                  started, "control_need_value")
        previous = cur["target_temperature"]
        target = previous + intent["delta"]
    else:
        target = intent["value"]
    if not config.TARGET_MIN <= target <= config.TARGET_MAX:
        db.audit(ctx.db_path, "CONTROL_REJECTED", user, f"chat target={target} out of range")
        return _control_reply(ctx, session, q, f"[E-ST-04] {MESSAGES['E-ST-04']} 요청한 값: {target:g} ℃",
                              started, "control_rejected", code="E-ST-04")
    pending = {"target": float(target), "previous": previous,
               "expires_at": time.time() + CONFIRM_SECONDS}
    prev_txt = f"{previous:g} → " if previous is not None else ""
    return _control_reply(ctx, session, q, f"난방수 목표 온도를 {prev_txt}{target:g} ℃로 바꾸려고 합니다. "
                          f"실행하려면 아래 '실행' 버튼을 누르세요. ({CONFIRM_SECONDS}초 안에)",
                          started, "control_pending", pending=pending)


def confirm_control(ctx: Context, session, pending):
    """'실행' 버튼. 시간이 지났거나 권한이 없으면 실행하지 않는다."""
    session = auth.require_login(session, role="admin")      # E-AUTH-03 / E-AUTH-04
    if not pending or time.time() > pending["expires_at"]:
        raise AppError("E-ST-05")
    return status.set_target_temperature(pending["target"], session, url=ctx.control_url, db_path=ctx.db_path)
