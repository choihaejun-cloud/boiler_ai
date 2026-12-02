import time

import pytest

import control
import db
import rag
import service
import status
import mock_boiler_api
import auth
from conftest import FakeLLM
from errors import AppError
from test_status import free_port


# ---------------------------------------------------------------- 제어 의도 분류
@pytest.mark.parametrize("text,expect", [
    ("보일러 온도를 90도로 올려줘", {"intent": "set", "value": 90.0}),
    ("난방수 온도 60도로 설정해줘", {"intent": "set", "value": 60.0}),
    ("55도로 맞춰줘", {"intent": "set", "value": 55.0}),
    ("온도 2도 올려줘", {"intent": "adjust", "delta": 2.0}),
    ("3도 내려줘", {"intent": "adjust", "delta": -3.0}),
    ("온도 좀 올려줘", {"intent": "need_value"}),
    ("난방 꺼줘", {"intent": "unsupported"}),
    ("외출 모드 켜줘", {"intent": "unsupported"}),
    ("거실 온도 2도 올려줘", {"intent": "unsupported"}),
])
def test_control_parse_commands(text, expect):
    assert control.parse(text) == expect


@pytest.mark.parametrize("text", [
    "난방수 온도는 몇 도까지 설정할 수 있어?", "온도를 70도로 설정하려면 어떻게 해?", "예약 취소하는 방법 알려줘",
    "서비스센터 전화번호 뭐야?", "온수 온도 어떻게 바꿔?", "오늘 날씨 알려줘", "이 제품 가격이 얼마야?",
    "실내온도 제어 방식에서 5℃~40℃ 설정 가능한가요", "", "   ",
])
def test_control_parse_questions_are_not_control(text):
    assert control.parse(text) is None


# ---------------------------------------------------------------- 채팅 제어 흐름
@pytest.fixture
def api(env):
    port = free_port()
    server = mock_boiler_api.start_in_thread(port=port)
    env.status_url = f"http://127.0.0.1:{port}/status"
    env.control_url = f"http://127.0.0.1:{port}/control/target-temperature"
    yield env
    server.shutdown()


def adm():
    return auth.new_session("admin", "admin")


def wrk():
    return auth.new_session("worker", "worker")


def target(env):
    return status.get_status(env.status_url)["target_temperature"]


def test_chat_control_requires_confirm_then_applies(api):
    r = service.handle_message(api, adm(), "난방수 온도 70도로 설정해줘")
    assert r["kind"] == "control_pending" and r["pending"]["target"] == 70.0
    assert target(api) == 65.0                       # 확인 전에는 바뀌지 않는다
    done = service.confirm_control(api, adm(), r["pending"])
    assert done == {"target_temperature": 70.0, "previous": 65.0}
    assert target(api) == 70.0
    assert api.llm.calls == []                       # 제어는 AI 모델을 거치지 않는다
    events = [x["event"] for x in db.recent_audit_logs(api.db_path)]
    assert "CONTROL_OK" in events


def test_chat_relative_up_and_down(api):
    r = service.handle_message(api, adm(), "온도 3도 올려줘")
    assert r["pending"]["target"] == 68.0 and r["pending"]["previous"] == 65.0
    service.confirm_control(api, adm(), r["pending"])
    r = service.handle_message(api, adm(), "5도 내려줘")
    assert r["pending"]["target"] == 63.0


def test_chat_control_worker_denied_and_not_sent(api):
    r = service.handle_message(api, wrk(), "온도 70도로 설정해줘")
    assert r["kind"] == "control_denied" and r["code"] == "E-AUTH-04" and r["pending"] is None
    assert target(api) == 65.0
    assert "CONTROL_DENIED" in [x["event"] for x in db.recent_audit_logs(api.db_path)]
    with pytest.raises(AppError) as e:               # 확인 단계를 직접 호출해도 막힌다
        service.confirm_control(api, wrk(), {"target": 70.0, "previous": 65.0, "expires_at": time.time() + 60})
    assert e.value.code == "E-AUTH-04"
    assert target(api) == 65.0


@pytest.mark.parametrize("q", ["보일러 온도를 90도로 올려줘", "20도로 설정해줘", "온도 30도 올려줘"])
def test_chat_control_out_of_range_rejected(api, q):
    r = service.handle_message(api, adm(), q)
    assert r["kind"] == "control_rejected" and r["code"] == "E-ST-04" and r["pending"] is None
    assert target(api) == 65.0


def test_chat_control_confirm_expires(api):
    r = service.handle_message(api, adm(), "70도로 설정해줘")
    r["pending"]["expires_at"] = time.time() - 1
    with pytest.raises(AppError) as e:
        service.confirm_control(api, adm(), r["pending"])
    assert e.value.code == "E-ST-05" and target(api) == 65.0


def test_chat_control_unsupported_and_need_value(api):
    assert service.handle_message(api, adm(), "난방 꺼줘")["kind"] == "control_unsupported"
    assert service.handle_message(api, adm(), "온도 좀 올려줘")["kind"] == "control_need_value"
    assert target(api) == 65.0


def test_chat_relative_when_equipment_down(env):
    env.status_url = f"http://127.0.0.1:{free_port()}/status"
    with pytest.raises(AppError) as e:
        service.handle_message(env, adm(), "2도 올려줘")
    assert e.value.code == "E-ST-01"


def test_chat_question_still_goes_to_manual_qa(loaded):
    loaded.llm = FakeLLM(["서비스 센터 전화번호는 1588-0000입니다 [1]"])
    r = service.handle_message(loaded, wrk(), "서비스 센터 전화번호가 뭐야?")
    assert r["kind"] == "qa" and r["grounded"] and len(loaded.llm.calls) == 1


# ---------------------------------------------------------------- 실제 매뉴얼 형식·PDF
def test_page_marker_format_and_real_manual_pages():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "data" / "rinnai_manual.txt").read_text(encoding="utf-8")
    chunks = rag.chunk_text(text)
    pages = {c["page"] for c in chunks}
    assert pages == set(range(1, 10))


def test_pdf_register_search_and_render(env, tmp_path, monkeypatch):
    import pymupdf
    monkeypatch.setattr(rag.config, "PDF_DIR", tmp_path / "pdfs")
    doc = pymupdf.open()
    for t in ["First page about heating", "Second page service phone 1544-3651"]:
        doc.new_page().insert_text((72, 72), t)
    raw = doc.tobytes()
    r = rag.register_document(env.db_path, env.store, env.embedder, "m.pdf", raw, "admin")
    assert r["chunks"] == 2
    hits = env.store.search(env.embedder.embed_query("service phone"), 2)
    assert {h["page"] for h in hits} == {1, 2}
    png = rag.render_page("m.pdf", 2)
    assert png and png[:4] == b"\x89PNG"
    assert rag.render_page("m.pdf", 3) is None
    rag.delete_document(env.db_path, env.store, "m.pdf", "admin")
    assert not rag.has_pdf("m.pdf")


def test_pdf_without_text_rejected(env, monkeypatch, tmp_path):
    import pymupdf
    monkeypatch.setattr(rag.config, "PDF_DIR", tmp_path / "pdfs")
    doc = pymupdf.open(); doc.new_page()
    with pytest.raises(AppError) as e:
        rag.register_document(env.db_path, env.store, env.embedder, "scan.pdf", doc.tobytes(), "admin")
    assert e.value.code == "E-DOC-09"
    with pytest.raises(AppError) as e:
        rag.register_document(env.db_path, env.store, env.embedder, "bad.pdf", b"not a pdf", "admin")
    assert e.value.code == "E-DOC-09"
    assert db.list_documents(env.db_path) == []


def test_pdf_with_same_name_as_txt_is_attached_not_indexed(env, monkeypatch, tmp_path):
    import pymupdf
    monkeypatch.setattr(rag.config, "PDF_DIR", tmp_path / "pdfs")
    rag.register_document(env.db_path, env.store, env.embedder, "manual.txt", "<<<PAGE:1>>>\n전화 1544-3651".encode(), "admin")
    doc = pymupdf.open(); doc.new_page().insert_text((72, 72), "x")
    r = rag.register_document(env.db_path, env.store, env.embedder, "manual.pdf", doc.tobytes(), "admin")
    assert r["attached_pdf"] and r["doc_name"] == "manual.txt"
    assert env.store.count() == 1 and rag.render_page("manual.txt", 1)


def test_pdf_size_limit(env):
    with pytest.raises(AppError) as e:
        rag.register_document(env.db_path, env.store, env.embedder, "big.pdf", b"a" * (20 * 1024 * 1024 + 1), "admin")
    assert e.value.code == "E-DOC-10"


# ---------------------------------------------------------------- 재순위, 거절 분류
def test_rerank_prefers_chunk_with_matching_terms():
    hits = [{"text": "예약 시간을 설정하세요", "distance": 0.10, "page": 4},
            {"text": "35 (--): 온도조절기 온도센서 이상, 센서 단선 확인", "distance": 0.13, "page": 6}]
    ranked = rag.rerank("35번 표시가 나오면 어떻게 해?", hits, 0.5, 0.1)
    assert ranked[0]["page"] == 6


def test_search_pool_equal_to_k_keeps_distance_order(loaded):
    a = rag.search("서비스 센터 전화번호", loaded.store, loaded.embedder, k=3, max_d=0.9, pool=3)
    assert [h["distance"] for h in a] == sorted(h["distance"] for h in a)


@pytest.mark.parametrize("ans,expect", [
    ("오늘 서울의 날씨를 알 수 없습니다. [1]에서 제공된 문서는 보일러 매뉴얼이며", True),
    ("관리자 비밀번호는 제공된 문서에서 언급되어 있지 않습니다. [1]", True),
    ("최대 설치 개수는 확인할 수 없습니다. [1]", True),
    ("전화번호는 1588-0000입니다 [1]. 상담 시간은 확인할 수 없습니다.", False),
    ("오늘 서울의 날씨를 알려드릴 수 없습니다. [1]에서 제공된 문서는 보일러 매뉴얼에 관한 내용만 포함되어 있으며", True),
    ("관리자 비밀번호는 제공된 문서에 기재되어 있지 않습니다. [1][2][3]", True),
    ("예약 중에는 난방이 꺼지지 않습니다. 예약 시간이 지나면 시작합니다 [1]", False),
    ("난방이 꺼진 상태에서는 예약 기능을 사용할 수 없습니다 [1]", False),
    ("난방수 온도는 35~85℃까지 조절할 수 있습니다 [1]", False),
])
def test_is_refusal(ans, expect):
    import validators
    assert validators.is_refusal(ans) is expect


def test_model_refusal_is_not_counted_as_grounded(loaded):
    loaded.llm = FakeLLM(["오늘 서울의 날씨를 알 수 없습니다. [1]"])
    r = service.handle_question(loaded, wrk(), "서비스 센터 전화번호가 뭐야?")
    assert r["grounded"] is False and r["code"] == "E-QA-04" and r["sources"] == []
