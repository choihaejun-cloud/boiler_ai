"""Streamlit 화면 스모크 테스트: 로그인 → 사이드바 → 질문 입력(Ollama 없음) 흐름이 예외 없이 그려지는지만 본다."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOILER_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("EMBED_BACKEND", "hash")
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:1")   # 일부러 닿지 않는 주소
    monkeypatch.chdir(ROOT)
    monkeypatch.syspath_prepend(str(ROOT))
    names = ("config", "db", "auth", "rag", "service", "status", "llm_client", "embedder", "validators", "errors")
    saved = {m: sys.modules.pop(m) for m in names if m in sys.modules}   # 앱이 새 설정으로 다시 import 하도록
    subprocess.run([sys.executable, "manage.py", "seed-demo"], check=True, cwd=ROOT,
                   env={**os.environ}, capture_output=True)
    import streamlit as st
    st.cache_resource.clear()   # 테스트마다 새 모듈/새 경로로 다시 만들도록
    yield tmp_path
    for m in names:                      # 다른 테스트가 쓰던 모듈(예외 클래스 포함)을 복원
        sys.modules.pop(m, None)
    sys.modules.update(saved)
    st.cache_resource.clear()


def at():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)


def test_login_wrong_password_then_ok_and_chat_error(app_env):
    app = at().run()
    assert not app.exception and app.text_input[0].label == "ID"
    app.text_input[0].set_value("worker"); app.text_input[1].set_value("틀린비번")
    app.button[0].click(); app.run()
    assert any("E-AUTH-01" in e.value for e in app.error)

    app.text_input[1].set_value("worker1234!"); app.button[0].click(); app.run()
    assert not app.exception
    assert any("worker" in m.value for m in app.sidebar.markdown)
    assert any("E-QA-02" in e.value for e in app.sidebar.error)   # Ollama 없음 안내
    # 일반 사용자에게는 업로드/로그 탭이 없다
    assert len(app.tabs) == 0

    app.chat_input[0].set_value("압력이 낮으면 어떻게 해?").run()
    assert any("E-QA-02" in e.value for e in app.error)


def test_admin_sees_log_tab(app_env):
    app = at().run()
    app.text_input[0].set_value("admin"); app.text_input[1].set_value("admin1234!")
    app.button[0].click(); app.run()
    assert not app.exception
    assert [t.label for t in app.tabs] == ["질의응답", "로그 조회"]


def _login(app, user, pw):
    app.text_input[0].set_value(user); app.text_input[1].set_value(pw)
    app.button[0].click(); app.run()
    assert not app.exception


def _mock_api(monkeypatch):
    sys.path.insert(0, str(ROOT))
    import mock_boiler_api
    import socket
    with socket.socket() as sk:      # config를 먼저 import하면 환경변수가 반영되지 않으므로 직접 빈 포트를 구한다
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    server = mock_boiler_api.start_in_thread(port=port)
    monkeypatch.setenv("STATUS_URL", f"http://127.0.0.1:{port}/status")
    monkeypatch.setenv("CONTROL_URL", f"http://127.0.0.1:{port}/control/target-temperature")
    return server, f"http://127.0.0.1:{port}/status"


def test_admin_chat_control_needs_button_then_changes_temp(app_env, monkeypatch):
    server, status_url = _mock_api(monkeypatch)
    try:
        import requests
        app = at().run(); _login(app, "admin", "admin1234!")
        app.chat_input[0].set_value("난방수 온도 72도로 설정해줘").run()
        assert not app.exception
        assert requests.get(status_url, timeout=2).json()["target_temperature"] == 65.0   # 버튼 전에는 그대로
        go = [b for b in app.button if b.key == "control_go"]
        assert go, "실행 버튼이 보여야 한다"
        go[0].click(); app.run()
        assert requests.get(status_url, timeout=2).json()["target_temperature"] == 72.0
        assert any("72" in s.value for s in app.success)
    finally:
        server.shutdown()


def test_worker_chat_control_denied_in_ui(app_env, monkeypatch):
    server, status_url = _mock_api(monkeypatch)
    try:
        import requests
        app = at().run(); _login(app, "worker", "worker1234!")
        app.chat_input[0].set_value("난방수 온도 72도로 설정해줘").run()
        assert not app.exception
        assert not [b for b in app.button if b.key == "control_go"]
        assert any("E-AUTH-04" in m.value for m in app.chat_message[-1].markdown) or any("E-AUTH-04" in m.value for m in app.markdown)
        assert requests.get(status_url, timeout=2).json()["target_temperature"] == 65.0
    finally:
        server.shutdown()
