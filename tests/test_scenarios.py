"""시연 시나리오 S1~S8 (data/../DEMO_SCENARIO.md 와 같은 순서). 가짜 LLM 사용: 프로그램 흐름·안전장치 검증용."""
from datetime import timedelta

import pytest

import auth
import db
import rag
import service
import validators
from conftest import SAMPLE, FakeLLM
from errors import AppError

PHONE_OK = "서비스 센터 전화번호는 1588-0000입니다 [1]"


def ask(env, session, q, history=None):
    env.max_distance = 0.9
    return service.handle_question(env, session, q, history)


def test_S1_login_lock_and_relogin(env):
    for _ in range(5):
        with pytest.raises(AppError) as e:
            auth.login(env.db_path, "worker", "틀림")
    with pytest.raises(AppError) as e:                       # 올바른 비번이어도 잠금 중
        auth.login(env.db_path, "worker", "worker-pass")
    assert e.value.code == "E-AUTH-02"
    later = db.utcnow() + timedelta(minutes=6)
    assert auth.login(env.db_path, "worker", "worker-pass", now=later)["role"] == "worker"


def test_S2_role_separation(env):
    admin = auth.login(env.db_path, "admin", "admin-pass")
    worker = auth.login(env.db_path, "worker", "worker-pass")
    assert auth.require_login(admin, role="admin")
    with pytest.raises(AppError) as e:
        auth.require_login(worker, role="admin")
    assert e.value.code == "E-AUTH-04"


def test_S3_upload_duplicate_and_bad_files(env):
    ok = rag.register_document(env.db_path, env.store, env.embedder, "m.txt", SAMPLE, "admin")
    assert ok["chunks"] == 6
    for name, data, code in [("m2.txt", SAMPLE, "E-DOC-05"), ("m.txt", b"x", "E-DOC-08"),
                             ("e.txt", b"", "E-DOC-04"), ("a.exe", b"abc", "E-DOC-01")]:
        with pytest.raises(AppError) as e:
            rag.register_document(env.db_path, env.store, env.embedder, name, data, "admin")
        assert e.value.code == code, (name, e.value.code)


def test_S4_grounded_answer_with_source_and_number_notice(loaded, worker_session):
    loaded.llm = FakeLLM([PHONE_OK])
    r = ask(loaded, worker_session, "서비스 센터 전화번호 알려줘")
    assert r["grounded"] and "1588-0000" in r["answer"] and "원문을 확인" in r["answer"]
    assert r["sources"] and r["sources"][0]["doc_name"] == "sample_manual.txt"


def test_S5_followup_uses_history(loaded, worker_session):
    loaded.llm = FakeLLM([PHONE_OK, "상담은 평일 오전 9시부터 오후 6시까지입니다 [1]"])
    r1 = ask(loaded, worker_session, "서비스 센터 전화번호 알려줘")
    hist = [{"role": "user", "content": "서비스 센터 전화번호 알려줘"}, {"role": "assistant", "content": r1["answer"]}]
    ask(loaded, worker_session, "상담 시간은?", hist)
    sent = " ".join(m["content"] for m in loaded.llm.calls[-1])
    assert "서비스 센터 전화번호 알려줘" in sent


def test_S6_unanswerable_question_never_reaches_llm(loaded, worker_session):
    loaded.max_distance = 0.0001
    loaded.llm = FakeLLM()
    r = service.handle_question(loaded, worker_session, "오늘 서울 날씨 알려줘")
    assert r["code"] == "E-QA-04" and not r["grounded"] and loaded.llm.calls == []


# ---- 치명적 오류 방지(S7): 지어낸 숫자·출처 없음·딴소리가 사용자에게 그대로 나가지 않는다
@pytest.mark.parametrize("bad", [
    "서비스 센터 전화번호는 1588-9999입니다 [1]",              # 전화번호 지어냄 (V3)
    "서비스 센터 전화번호는 1588-0000입니다",                    # 출처 표기 없음 (V2)
    "Customer service number is 1588-0000 [1]",               # 한국어 아님 (V4)
    "무상 보증 기간은 10년이고 열교환기는 99년입니다 [1]",       # 근거에 없는 수치 (V3)
])
def test_S7_fatal_wrong_answers_are_blocked(loaded, worker_session, bad):
    loaded.llm = FakeLLM([bad, bad])
    r = ask(loaded, worker_session, "서비스 센터 전화번호 알려줘")
    assert not r["grounded"] and r["code"] == "E-QA-05"
    assert bad not in r["answer"]
    assert len(loaded.llm.calls) == 2, "재생성 1회 후 안전 응답"


def test_S7b_retry_can_recover(loaded, worker_session):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-9999입니다 [1]", PHONE_OK])
    r = ask(loaded, worker_session, "서비스 센터 전화번호 알려줘")
    assert r["grounded"] and "1588-0000" in r["answer"]


def test_S8_ollama_down_and_recovery(loaded, worker_session):
    loaded.llm = FakeLLM(error="E-QA-02")
    with pytest.raises(AppError) as e:
        ask(loaded, worker_session, "압력이 낮으면?")
    assert e.value.code == "E-QA-02"
    loaded.llm = FakeLLM([PHONE_OK])
    assert ask(loaded, worker_session, "서비스 센터 전화번호 알려줘")["grounded"]


def test_input_validation_and_logging(loaded, worker_session):
    for q in ["", "   ", "가" * 501]:
        with pytest.raises(AppError) as e:
            ask(loaded, worker_session, q)
        assert e.value.code == "E-QA-01"
    loaded.llm = FakeLLM([PHONE_OK])
    ask(loaded, worker_session, "서비스 센터 전화번호 알려줘")
    log = db.recent_chat_logs(loaded.db_path)
    assert len(log) == 1 and log[0]["grounded"] == 1
