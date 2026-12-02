"""Boiler AI Assistant - Streamlit 화면. 실행: streamlit run app.py"""
import pandas as pd
import streamlit as st

import auth
import config
import db
import llm_client
import rag
import service
import status
from embedder import get_embedder
from errors import AppError

st.set_page_config(page_title="Boiler AI Assistant", layout="wide")


@st.cache_resource(show_spinner="AI 구성요소를 불러오는 중입니다 (첫 실행은 임베딩 모델을 내려받아 오래 걸릴 수 있습니다)...")
def get_context():
    db.init_db(config.DB_PATH)
    return service.Context(
        db_path=config.DB_PATH,
        store=rag.VectorStore(config.CHROMA_DIR),
        embedder=get_embedder(),
        llm=llm_client.OllamaClient(),
    )


ctx = get_context()
ss = st.session_state
ss.setdefault("session", None)
ss.setdefault("messages", [])
ss.setdefault("pending_control", None)


def show_error(e: AppError):
    st.error(f"[{e.code}] {e.message}")


# ------------------------------------------------------------------ 로그인 화면
def login_screen():
    st.title("Boiler AI Assistant")
    st.caption("보일러 매뉴얼을 근거로 답하는 AI 어시스턴트")
    if db.count_users(config.DB_PATH) == 0:
        st.warning("등록된 계정이 없습니다. 터미널에서 `python manage.py seed-demo` 또는 `python manage.py add-user` 를 먼저 실행하세요.")
    with st.form("login"):
        user_id = st.text_input("ID")
        password = st.text_input("비밀번호", type="password")
        if st.form_submit_button("로그인"):
            try:
                ss.session = auth.login(config.DB_PATH, user_id.strip(), password)
                ss.messages = []
                st.rerun()
            except AppError as e:
                show_error(e)


# ------------------------------------------------------------------ 사이드바
def sidebar(session):
    with st.sidebar:
        st.markdown(f"**{session['user_id']}** ({session['role']})")
        if st.button("로그아웃"):
            ss.session = None
            ss.messages = []
            ss.pending_control = None
            st.rerun()
        st.divider()

        # AI 서버 점검
        try:
            ctx.llm.ensure_ready()
            st.success(f"AI 서버 정상 ({config.LLM_MODEL})")
        except AppError as e:
            show_error(e)

        st.subheader("등록 문서")
        docs = db.list_documents(config.DB_PATH)
        if not docs:
            st.caption("등록된 문서가 없습니다.")
        for d in docs:
            c1, c2 = st.columns([3, 1])
            pdf_note = " · 원본 PDF 연결" if rag.has_pdf(d["doc_name"]) else ""
            c1.write(f"{d['doc_name']}  \n청크 {d['chunk_count']}개{pdf_note}")
            if session["role"] == "admin" and c2.button("삭제", key=f"del_{d['doc_name']}"):
                try:
                    rag.delete_document(config.DB_PATH, ctx.store, d["doc_name"], session["user_id"])
                    st.rerun()
                except AppError as e:
                    show_error(e)

        if session["role"] == "admin":
            st.subheader("문서 업로드")
            up = st.file_uploader("매뉴얼 txt(5MB 이하) 또는 pdf(20MB 이하)", type=None, key="uploader")
            st.caption("같은 이름의 txt가 이미 있으면 pdf는 출처 페이지 이미지용으로만 연결됩니다.")
            if up is not None and st.button("등록"):
                try:
                    with st.spinner("색인 중..."):
                        r = rag.register_document(config.DB_PATH, ctx.store, ctx.embedder, up.name, up.getvalue(),
                                                  session["user_id"])
                    if r.get("attached_pdf"):
                        st.success(f"원본 PDF를 {r['doc_name']}에 연결했습니다. 출처에 페이지 이미지가 표시됩니다.")
                    else:
                        st.success(f"등록 완료: {r['doc_name']} (청크 {r['chunks']}개)")
                    st.rerun()
                except AppError as e:
                    show_error(e)

        st.divider()
        st.subheader("설비 상태")
        if st.button("상태 조회"):
            try:
                s = status.get_status()
                st.metric("온도", f"{s['temperature']:.1f} ℃")
                st.metric("압력", f"{s['pressure']:.2f} bar")
                st.metric("동작 상태", s["state"])
                if "target_temperature" in s:
                    st.metric("목표 온도", f"{s['target_temperature']:.1f} ℃")
                st.caption(f"조회 시각: {s['queried_at']}")
            except AppError as e:
                show_error(e)

        if session["role"] == "admin":
            st.subheader("목표 온도 설정")
            target = st.number_input("목표 온도 (35~85 ℃)", min_value=float(config.TARGET_MIN),
                                     max_value=float(config.TARGET_MAX), value=65.0, step=1.0, key="target_temp")
            ok = st.checkbox("설정을 변경하는 것을 확인했습니다", key="target_confirm")
            if st.button("온도 적용", disabled=not ok):
                try:
                    r = status.set_target_temperature(target, session)
                    st.success(f"목표 온도를 {r['previous']:.1f} → {r['target_temperature']:.1f} ℃로 변경했습니다.")
                except AppError as e:
                    show_error(e)


# ------------------------------------------------------------------ 채팅
def render_sources(sources):
    if not sources:
        return
    with st.expander("출처 보기"):
        for s in sources:
            page = f" (p.{s['page']})" if s["page"] != -1 else ""
            st.markdown(f"**[{s['n']}] {s['doc_name']}{page}**")
            st.text(s["text"])
            img = rag.render_page(s["doc_name"], s["page"])
            if img:
                st.image(img, caption=f"{s['doc_name']} p.{s['page']} 원본 페이지")


def chat_screen(session):
    st.title("Boiler AI Assistant")
    for m in ss.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m["role"] == "assistant":
                render_sources(m.get("sources"))

    pending_control_ui(session)

    question = st.chat_input("매뉴얼에 대해 질문하거나 온도를 바꿔 보세요 (1~500자)")
    if not question:
        return
    ss.pending_control = None
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        try:
            with st.spinner("처리 중..."):
                history = [{"role": m["role"], "content": m["content"]} for m in ss.messages]
                r = service.handle_message(ctx, ss.session, question, history)
            st.markdown(r["answer"])
            render_sources(r["sources"])
            ss.messages += [{"role": "user", "content": question},
                            {"role": "assistant", "content": r["answer"], "sources": r["sources"]}]
            if r["kind"] == "control_pending":
                ss.pending_control = r["pending"]
                st.rerun()
        except AppError as e:
            if e.code == "E-AUTH-03":
                ss.session = None
                st.rerun()
            show_error(e)


def pending_control_ui(session):
    """제어 요청 확인 영역. 버튼을 눌러야만 설비 API가 호출된다."""
    p = ss.get("pending_control")
    if not p:
        return
    with st.container(border=True):
        prev = f"{p['previous']:g} → " if p["previous"] is not None else ""
        st.write(f"변경 확인: 난방수 목표 온도 {prev}{p['target']:g} ℃")
        c1, c2 = st.columns(2)
        if c1.button("실행", key="control_go"):
            try:
                r = service.confirm_control(ctx, ss.session, p)
                msg = f"목표 온도를 {r['previous']:g} → {r['target_temperature']:g} ℃로 변경했습니다."
                ss.messages.append({"role": "assistant", "content": msg, "sources": []})
                ss.pending_control = None
                st.success(msg)
            except AppError as e:
                ss.pending_control = None
                show_error(e)
        if c2.button("취소", key="control_cancel"):
            ss.pending_control = None
            ss.messages.append({"role": "assistant", "content": "온도 변경을 취소했습니다.", "sources": []})
            st.rerun()


def log_screen():
    st.subheader("질의응답 이력 (chat_log)")
    st.dataframe(pd.DataFrame(db.recent_chat_logs(config.DB_PATH)), use_container_width=True)
    st.subheader("감사 기록 (audit_log)")
    st.dataframe(pd.DataFrame(db.recent_audit_logs(config.DB_PATH)), use_container_width=True)


# ------------------------------------------------------------------ 진입
def main():
    if ss.session is None:
        login_screen()
        return
    try:
        session = auth.require_login(ss.session)  # 만료되면 E-AUTH-03
    except AppError as e:
        ss.session = None
        show_error(e)
        login_screen()
        return
    sidebar(session)
    if session["role"] == "admin":
        tab_chat, tab_log = st.tabs(["질의응답", "로그 조회"])
        with tab_chat:
            chat_screen(session)
        with tab_log:
            log_screen()
    else:
        chat_screen(session)


main()
