import pytest

import db
import rag
from conftest import SAMPLE
from errors import AppError


def reg(env, name="m.txt", raw=SAMPLE):
    return rag.register_document(env.db_path, env.store, env.embedder, name, raw, "admin")


def test_register_ok_stores_chunks_and_list(env):
    r = reg(env)
    assert r["chunks"] == 6
    assert env.store.count("m.txt") == 6
    assert db.list_documents(env.db_path)[0]["chunk_count"] == 6
    assert db.recent_audit_logs(env.db_path)[0]["event"] == "UPLOAD"


def test_chunk_metadata_has_page(env):
    reg(env)
    hits = env.store.search(env.embedder.embed_query("서비스 센터 전화번호"), 1)
    assert hits[0]["page"] == 6 and hits[0]["doc_name"] == "m.txt"


def test_reject_non_txt(env):
    with pytest.raises(AppError) as e:
        reg(env, "m.exe", b"abc")
    assert e.value.code == "E-DOC-01"


def test_reject_over_5mb(env):
    with pytest.raises(AppError) as e:
        reg(env, "big.txt", b"a" * (5 * 1024 * 1024 + 1))
    assert e.value.code == "E-DOC-02"
    assert env.store.count() == 0


def test_accept_exactly_5mb(env):
    assert reg(env, "edge.txt", ("가나다라 " * 1_000_000).encode("utf-8")[: 5 * 1024 * 1024].decode("utf-8", "ignore").encode("utf-8"))["chunks"] > 0


def test_reject_empty_and_blank(env):
    for raw in (b"", b"   \n  "):
        with pytest.raises(AppError) as e:
            reg(env, "e.txt", raw)
        assert e.value.code == "E-DOC-04"


def test_cp949_korean_file_is_accepted(env):
    raw = "보일러 점검은 서비스 센터에 문의하세요.".encode("cp949")
    assert reg(env, "cp.txt", raw)["chunks"] == 1


def test_undecodable_file_rejected(env):
    with pytest.raises(AppError) as e:
        reg(env, "bin.txt", bytes([0xff, 0xfe, 0x80, 0x81, 0xff, 0xfd, 0x00, 0x9f]) * 10)
    assert e.value.code == "E-DOC-03"


def test_duplicate_content_rejected_by_hash(env):
    reg(env, "a.txt")
    with pytest.raises(AppError) as e:
        reg(env, "b.txt")  # 이름만 다르고 내용이 같음
    assert e.value.code == "E-DOC-05"
    assert env.store.count() == 6


def test_same_name_different_content_rejected(env):
    reg(env, "a.txt")
    with pytest.raises(AppError) as e:
        reg(env, "a.txt", "다른 내용입니다".encode("utf-8"))
    assert e.value.code == "E-DOC-08"


def test_rollback_when_store_fails(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("chroma down")
    # 일부 청크가 들어간 뒤 실패하는 상황을 만든다
    orig = env.store.add_chunks

    def add_then_fail(doc, chunks, embs):
        orig(doc, chunks, embs)
        raise RuntimeError("chroma write failed")
    monkeypatch.setattr(env.store, "add_chunks", add_then_fail)
    # add_chunks가 ids를 돌려주기 전에 예외가 나므로, 컬렉션에 남은 청크는 doc_name 기준으로 정리되어야 한다
    with pytest.raises(AppError) as e:
        reg(env)
    assert e.value.code == "E-DOC-06"
    assert db.list_documents(env.db_path) == []
    assert env.store.count("m.txt") == 0, "반쯤 저장된 청크가 남으면 안 된다"


def test_rollback_when_sqlite_fails(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("sqlite locked")
    monkeypatch.setattr(db, "insert_document", boom)
    with pytest.raises(AppError) as e:
        reg(env)
    assert e.value.code == "E-DOC-06"
    assert env.store.count() == 0


def test_delete_removes_chunks_and_row(env):
    reg(env)
    rag.delete_document(env.db_path, env.store, "m.txt", "admin")
    assert env.store.count() == 0 and db.list_documents(env.db_path) == []
    assert db.recent_audit_logs(env.db_path)[0]["event"] == "DELETE"


def test_delete_unknown_document(env):
    with pytest.raises(AppError) as e:
        rag.delete_document(env.db_path, env.store, "none.txt", "admin")
    assert e.value.code == "E-DOC-07"


def test_chunking_without_page_marks_uses_size_and_overlap():
    text = "가" * 2000
    chunks = rag.chunk_text(text)
    assert all(c["page"] == -1 for c in chunks)
    assert len(chunks) == 3 and max(len(c["text"]) for c in chunks) <= 800
