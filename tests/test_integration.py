"""기능 간 연동: 업로드 → 로그인 → 질문 → 삭제 → 재질문, 재시작 후 데이터 유지, 로그 확인."""
import auth
import db
import rag
import service
from conftest import SAMPLE, FakeLLM
from embedder import HashEmbedder

Q = "서비스 센터 전화번호 알려줘"


def test_upload_ask_delete_ask(env):
    admin = auth.login(env.db_path, "admin", "admin-pass")
    worker = auth.login(env.db_path, "worker", "worker-pass")
    env.max_distance = 0.8

    rag.register_document(env.db_path, env.store, env.embedder, "m.txt", SAMPLE, admin["user_id"])
    env.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    r1 = service.handle_question(env, worker, Q)
    assert r1["grounded"] and r1["sources"][0]["page"] == 6

    rag.delete_document(env.db_path, env.store, "m.txt", admin["user_id"])
    env.llm = FakeLLM()
    r2 = service.handle_question(env, worker, Q)
    assert r2["code"] == "E-QA-04" and env.llm.calls == [], "삭제한 문서 내용은 더 이상 검색되면 안 된다"

    events = [a["event"] for a in db.recent_audit_logs(env.db_path)]
    assert events[:2] == ["DELETE", "LOGIN"] or {"LOGIN", "UPLOAD", "DELETE"} <= set(events)
    chats = db.recent_chat_logs(env.db_path)
    assert [c["grounded"] for c in chats] == [0, 1]


def test_data_survives_restart(loaded, tmp_path):
    reopened = rag.VectorStore(tmp_path / "chroma")   # 서버 재시작 후 같은 경로를 다시 연다
    assert reopened.count("sample_manual.txt") == 6
    assert len(db.list_documents(loaded.db_path)) == 1
    loaded.store = reopened
    loaded.max_distance = 0.8
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    r = service.handle_question(loaded, auth.new_session("worker", "worker"), Q)
    assert r["grounded"]


def test_status_and_chat_are_independent(loaded, worker_session):
    """설비 조회가 실패해도 질의응답은 계속 동작한다."""
    import status
    from errors import AppError
    try:
        status.get_status("http://127.0.0.1:1/status", timeout=0.5)
    except AppError as e:
        assert e.code == "E-ST-01"
    loaded.max_distance = 0.8
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    assert service.handle_question(loaded, worker_session, Q)["grounded"]


def test_session_expiry_mid_use_then_relogin_keeps_history_in_log(loaded):
    from datetime import timedelta
    import pytest
    from errors import AppError
    loaded.max_distance = 0.8
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    s = auth.login(loaded.db_path, "worker", "worker-pass")
    service.handle_question(loaded, s, Q)
    s["expires_at"] = db.utcnow() - timedelta(seconds=1)
    with pytest.raises(AppError) as e:
        service.handle_question(loaded, s, Q)
    assert e.value.code == "E-AUTH-03"
    s2 = auth.login(loaded.db_path, "worker", "worker-pass")
    assert len(db.recent_chat_logs(loaded.db_path)) == 1 and s2["user_id"] == "worker"
