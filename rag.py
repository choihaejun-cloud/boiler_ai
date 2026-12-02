"""청킹, 임베딩, 벡터DB(Chroma) 저장·삭제, 검색, 거리 필터, 문서 등록·삭제."""
import hashlib
import re
import uuid
from pathlib import Path

import config
import db
from errors import AppError

COLLECTION = "boiler_docs"
_PAGE_RE = re.compile(
    r"^\s*(?:\[\s*p\.?\s*(\d+)\s*\]|-{2,}\s*(\d+)\s*페이지\s*-{2,}|={2,}\s*page\s*(\d+)\s*={2,}"
    r"|<{3}\s*PAGE\s*:\s*(\d+)\s*>{3})\s*$",
    re.IGNORECASE | re.MULTILINE,
)


# ---------------------------------------------------------------- 청킹
def _split_long(text, size, overlap):
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        out.append(text[start:start + size].strip())
        if start + size >= len(text):
            break
        start += size - overlap
    return [c for c in out if c]


def chunk_text(text, size=config.CHUNK_SIZE, overlap=config.CHUNK_OVERLAP, page_max=config.PAGE_MAX_CHARS):
    """페이지 표시([p.3], '--- 3 페이지 ---', <<<PAGE:3>>>, 폼피드)가 있으면 페이지 단위, 없으면 size/overlap 단위로 자른다.

    반환: [{"text", "page", "chunk_idx"}]  (페이지 정보가 없으면 page = -1)
    """
    pages = []  # (page, text)
    marks = list(_PAGE_RE.finditer(text))
    if marks:
        head = text[:marks[0].start()].strip()
        if head:
            pages.append((-1, head))
        for i, m in enumerate(marks):
            num = int(next(g for g in m.groups() if g))
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            body = text[m.end():end].strip()
            if body:
                pages.append((num, body))
    elif "\f" in text:
        for i, body in enumerate(text.split("\f"), start=1):
            if body.strip():
                pages.append((i, body.strip()))
    else:
        pages.append((-1, text))

    chunks = []
    for page, body in pages:
        limit = page_max if page != -1 else size
        parts = [body] if len(body) <= limit else _split_long(body, size, overlap)
        for p in parts:
            chunks.append({"text": p, "page": page, "chunk_idx": len(chunks)})
    return chunks


# ---------------------------------------------------------------- 벡터DB
class VectorStore:
    """Chroma 컬렉션(boiler_docs) 래퍼. ID는 uuid4, 메타데이터에 doc_name/page/chunk_idx."""

    def __init__(self, path=config.CHROMA_DIR):
        import chromadb

        Path(path).mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(path))
        self.col = self.client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})

    def add_chunks(self, doc_name, chunks, embeddings):
        ids = [str(uuid.uuid4()) for _ in chunks]
        self.col.add(
            ids=ids,
            documents=[c["text"] for c in chunks],
            embeddings=embeddings,
            metadatas=[{"doc_name": doc_name, "page": c["page"], "chunk_idx": c["chunk_idx"]} for c in chunks],
        )
        return ids

    def delete_ids(self, ids):
        if ids:
            self.col.delete(ids=ids)

    def delete_doc(self, doc_name):
        self.col.delete(where={"doc_name": doc_name})

    def count(self, doc_name=None):
        if doc_name is None:
            return self.col.count()
        return len(self.col.get(where={"doc_name": doc_name}, include=[])["ids"])

    def search(self, query_embedding, k):
        n = self.col.count()
        if n == 0:
            return []
        res = self.col.query(query_embeddings=[query_embedding], n_results=min(k, n),
                             include=["documents", "metadatas", "distances"])
        hits = []
        for i in range(len(res["ids"][0])):
            md = res["metadatas"][0][i]
            hits.append({"id": res["ids"][0][i], "text": res["documents"][0][i], "doc_name": md["doc_name"],
                         "page": md["page"], "chunk_idx": md["chunk_idx"], "distance": res["distances"][0][i]})
        return hits


def filter_by_distance(hits, max_d=config.MAX_DISTANCE):
    return [h for h in hits if h["distance"] <= max_d]


_TOKEN_RE = re.compile(r"[A-Za-z]+[\w\-]*\d+[\w\-]*|\d+|[A-Za-z]{2,}")


def _bi(text):
    s = re.sub(r"\W+", "", text.lower())
    return {s[i:i + 2] for i in range(len(s) - 1)}


def rerank_score(question, hit, lex_w=config.RERANK_LEX, tok_w=config.RERANK_TOK):
    """높을수록 좋은 점수. (1 - 거리) + 질문 글자쌍이 청크에 들어 있는 비율 + 영문·숫자 토큰 일치."""
    qb = _bi(question)
    lex = len(qb & _bi(hit["text"])) / len(qb) if qb else 0.0
    toks = {t.lower() for t in _TOKEN_RE.findall(question)}
    text = hit["text"].lower()
    tok = sum(1 for t in toks if t in text) if toks else 0
    return (1 - hit["distance"]) + lex_w * lex + tok_w * tok


def rerank(question, hits, lex_w=config.RERANK_LEX, tok_w=config.RERANK_TOK):
    return sorted(hits, key=lambda h: rerank_score(question, h, lex_w, tok_w), reverse=True)


def search(question, store, embedder, k=config.TOP_K, max_d=config.MAX_DISTANCE, pool=None):
    """후보를 넉넉히 뽑아 거리 필터 → 재순위 → 상위 k개. pool이 k 이하면 재순위 없이 기존 방식."""
    pool = config.RERANK_POOL if pool is None else pool
    hits = filter_by_distance(store.search(embedder.embed_query(question), max(k, pool)), max_d)
    if pool > k:
        hits = rerank(question, hits)
    return hits[:k]


# ---------------------------------------------------------------- 문서 등록·삭제
def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise AppError("E-DOC-03")


def pdf_to_text(raw: bytes) -> str:
    """PDF 각 쪽 앞에 <<<PAGE:n>>> 표시를 붙인 텍스트로 바꾼다. 글자가 없으면(스캔본) E-DOC-09."""
    import pymupdf
    try:
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            parts = [f"<<<PAGE:{i}>>>\n{page.get_text().strip()}" for i, page in enumerate(doc, start=1)]
    except Exception as e:
        raise AppError("E-DOC-09", str(e)) from e
    if not any(p.split("\n", 1)[1].strip() for p in parts):
        raise AppError("E-DOC-09")
    return "\n\n".join(parts)


def _pdf_path(doc_name):
    return Path(config.PDF_DIR) / (Path(doc_name).stem + ".pdf")


def has_pdf(doc_name) -> bool:
    return _pdf_path(doc_name).exists()


def render_page(doc_name, page, zoom=1.3):
    """출처 페이지를 PNG 바이트로. 원본 PDF가 없거나 쪽 번호가 범위 밖이면 None."""
    path = _pdf_path(doc_name)
    if page is None or page < 1 or not path.exists():
        return None
    import pymupdf
    try:
        with pymupdf.open(path) as doc:
            if page > len(doc):
                return None
            return doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    except Exception:
        return None


def _save_pdf(doc_name, raw):
    path = _pdf_path(doc_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def attach_pdf(db_path, filename, raw: bytes, user_id):
    """이미 등록된 txt와 이름(확장자 제외)이 같은 PDF는 색인하지 않고 출처 이미지용으로만 연결한다."""
    stem = Path(filename).stem
    txt_name = next((d["doc_name"] for d in db.list_documents(db_path)
                     if d["doc_name"].lower().endswith(".txt") and Path(d["doc_name"]).stem == stem), None)
    if txt_name is None:
        return None
    import pymupdf
    try:
        with pymupdf.open(stream=raw, filetype="pdf"):
            pass
    except Exception as e:
        raise AppError("E-DOC-09", str(e)) from e
    _save_pdf(txt_name, raw)
    db.audit(db_path, "UPLOAD", user_id, f"{filename} (원본 PDF 연결: {txt_name})")
    return {"doc_name": txt_name, "chunks": 0, "attached_pdf": True}


def register_document(db_path, store, embedder, filename, raw: bytes, user_id):
    """검증 → 청킹·임베딩 → Chroma 저장 → SQLite 기록. 중간에 실패하면 이번 등록분을 모두 되돌린다."""
    lower = filename.lower()
    is_pdf = lower.endswith(".pdf")
    if not (lower.endswith(".txt") or is_pdf):
        raise AppError("E-DOC-01")
    if len(raw) > (config.MAX_PDF_BYTES if is_pdf else config.MAX_UPLOAD_BYTES):
        raise AppError("E-DOC-10" if is_pdf else "E-DOC-02")
    if len(raw) == 0:
        raise AppError("E-DOC-04")
    if is_pdf:
        attached = attach_pdf(db_path, filename, raw, user_id)
        if attached:
            return attached
        text = pdf_to_text(raw)
    else:
        text = _decode(raw)
    if not text.strip():
        raise AppError("E-DOC-04")

    file_hash = hashlib.sha256(raw).hexdigest()
    if db.find_document(db_path, file_hash=file_hash):
        raise AppError("E-DOC-05")
    if db.find_document(db_path, doc_name=filename):
        raise AppError("E-DOC-08")

    chunks = chunk_text(text)
    added_ids = []
    try:
        embeddings = embedder.embed_passages([c["text"] for c in chunks])
        added_ids = store.add_chunks(filename, chunks, embeddings)
        db.insert_document(db_path, filename, file_hash, len(chunks), user_id)
        if is_pdf:
            _save_pdf(filename, raw)
    except Exception as e:  # 롤백: 반쯤 저장된 상태를 남기지 않는다
        # add_chunks가 중간에 실패하면 added_ids를 모를 수 있으므로 이름 기준으로도 지운다.
        # (같은 이름의 문서가 없음은 위에서 확인했으므로 다른 문서를 지우지 않는다)
        for cleanup in (lambda: store.delete_ids(added_ids), lambda: store.delete_doc(filename)):
            try:
                cleanup()
            except Exception:
                pass
        raise AppError("E-DOC-06", str(e)) from e
    db.audit(db_path, "UPLOAD", user_id, f"{filename} ({len(chunks)} chunks)")
    return {"doc_name": filename, "chunks": len(chunks)}


def delete_document(db_path, store, doc_name, user_id):
    if not db.find_document(db_path, doc_name=doc_name):
        raise AppError("E-DOC-07")
    try:
        store.delete_doc(doc_name)  # 벡터 청크를 먼저 지운다. 실패하면 목록도 그대로 둔다.
    except Exception as e:
        raise AppError("E-DOC-06", str(e)) from e
    db.delete_document_row(db_path, doc_name)
    try:
        _pdf_path(doc_name).unlink(missing_ok=True)
    except OSError:
        pass
    db.audit(db_path, "DELETE", user_id, doc_name)
