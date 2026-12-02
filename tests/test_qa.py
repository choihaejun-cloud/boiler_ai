import json

import pytest

import db
import service
from conftest import FakeLLM
from errors import AppError

PHONE_Q = "서비스 센터 전화번호 알려줘"


def ask(env, session, q, history=None, max_d=0.8):
    env.max_distance = max_d  # 해시 임베딩 기준: 전화번호 질문은 6페이지만 통과
    return service.handle_question(env, session, q, history)


def last_chat(env):
    return db.recent_chat_logs(env.db_path, 1)[0]


def test_grounded_answer_has_sources_and_numeric_notice(loaded, worker_session):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    r = ask(loaded, worker_session, PHONE_Q)
    assert r["grounded"] and r["code"] is None
    assert "1588-0000" in r["answer"] and "원문을 확인하세요" in r["answer"]
    assert r["sources"][0]["page"] == 6 and r["sources"][0]["doc_name"] == "sample_manual.txt"
    assert len(loaded.llm.calls) == 1


def test_no_numbers_no_notice(loaded, worker_session):
    loaded.llm = FakeLLM(["전화번호는 서비스 센터 전화번호 항목에서 확인하세요 [1]"])
    r = ask(loaded, worker_session, PHONE_Q)
    assert r["grounded"] and "원문을 확인하세요" not in r["answer"]


def test_no_hits_skips_llm_and_returns_fixed_message(loaded, worker_session):
    loaded.llm = FakeLLM()
    r = ask(loaded, worker_session, "우주선 발사 방법과 피자 레시피", max_d=0.5)
    assert r["code"] == "E-QA-04" and not r["grounded"] and r["sources"] == []
    assert "찾지 못했습니다" in r["answer"]
    assert loaded.llm.calls == [], "근거가 없으면 LLM을 호출하면 안 된다"
    assert last_chat(loaded)["grounded"] == 0


def test_empty_database_gives_no_hits(env, worker_session):
    env.llm = FakeLLM()
    r = ask(env, worker_session, PHONE_Q)
    assert r["code"] == "E-QA-04" and env.llm.calls == []


def test_validation_failure_regenerates_once_then_passes(loaded, worker_session):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-9999입니다 [1]",      # V3 실패
                          "서비스 센터 전화번호는 1588-0000입니다 [1]"])     # 재생성 통과
    r = ask(loaded, worker_session, PHONE_Q)
    assert r["grounded"] and "1588-0000" in r["answer"]
    assert len(loaded.llm.calls) == 2
    assert "V3" in loaded.llm.calls[1][-1]["content"], "재생성 요청에 실패 사유가 들어가야 한다"


def test_two_failures_return_safe_answer(loaded, worker_session):
    loaded.llm = FakeLLM(["전화번호는 1588-9999입니다 [1]", "전화번호는 1588-8888입니다 [1]"])
    r = ask(loaded, worker_session, PHONE_Q)
    assert r["code"] == "E-QA-05" and not r["grounded"]
    assert "직접 확인" in r["answer"] and r["sources"], "안전 응답에도 출처는 보여준다"
    assert "V3" in r["failures"]
    assert len(loaded.llm.calls) == 2, "재생성은 1회만"


def test_history_is_passed_to_llm(loaded, worker_session):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    hist = [{"role": "user", "content": "보일러 모델이 뭐야?"}, {"role": "assistant", "content": "BX-100입니다."}]
    ask(loaded, worker_session, PHONE_Q, hist)
    msgs = loaded.llm.calls[0]
    assert msgs[0]["role"] == "system" and "참고 문서" in msgs[0]["content"]
    assert [m["content"] for m in msgs[1:3]] == ["보일러 모델이 뭐야?", "BX-100입니다."]
    assert "[참고 문서]" in msgs[-1]["content"] and PHONE_Q in msgs[-1]["content"]


def test_history_limited_to_recent_turns(loaded, worker_session):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    hist = []
    for i in range(10):
        hist += [{"role": "user", "content": f"질문{i}"}, {"role": "assistant", "content": f"답{i}"}]
    ask(loaded, worker_session, PHONE_Q, hist)
    assert len(loaded.llm.calls[0]) == 1 + 6 + 1  # system + 3턴(6개) + 현재 질문


@pytest.mark.parametrize("q", ["", "   ", "가" * 501])
def test_question_length_error_does_not_call_llm(loaded, worker_session, q):
    loaded.llm = FakeLLM()
    with pytest.raises(AppError) as e:
        ask(loaded, worker_session, q)
    assert e.value.code == "E-QA-01" and loaded.llm.calls == []


def test_expired_session_rejected(loaded):
    from datetime import timedelta
    import auth
    s = auth.new_session("worker", "worker", now=db.utcnow() - timedelta(minutes=31))
    with pytest.raises(AppError) as e:
        ask(loaded, s, PHONE_Q)
    assert e.value.code == "E-AUTH-03"


def test_no_session_rejected(loaded):
    with pytest.raises(AppError) as e:
        ask(loaded, None, PHONE_Q)
    assert e.value.code == "E-AUTH-03"


@pytest.mark.parametrize("code", ["E-QA-02", "E-QA-03"])
def test_ollama_problem_is_reported(loaded, worker_session, code):
    loaded.llm = FakeLLM(error=code)
    with pytest.raises(AppError) as e:
        ask(loaded, worker_session, PHONE_Q)
    assert e.value.code == code


def test_chat_log_saved_with_sources_and_time(loaded, worker_session):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    ask(loaded, worker_session, PHONE_Q)
    row = last_chat(loaded)
    assert row["user_id"] == "worker" and row["question"] == PHONE_Q and row["grounded"] == 1
    assert json.loads(row["sources"])[0]["page"] == 6 and row["response_ms"] >= 0
