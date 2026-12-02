import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth  # noqa: E402
import db  # noqa: E402
import rag  # noqa: E402
import service  # noqa: E402
from embedder import HashEmbedder  # noqa: E402
from errors import AppError  # noqa: E402

SAMPLE = (Path(__file__).resolve().parent.parent / "data" / "sample_manual.txt").read_bytes()


class FakeLLM:
    """Ollama 대신 미리 정한 답변을 순서대로 돌려주는 가짜 LLM."""

    def __init__(self, replies=None, error=None):
        self.replies = list(replies or [])
        self.error = error
        self.calls = []

    def ensure_ready(self):
        if self.error:
            raise AppError(self.error)

    def chat(self, messages):
        self.calls.append(messages)
        return self.replies.pop(0) if self.replies else "기본 답변입니다 [1]"


@pytest.fixture
def env(tmp_path):
    db_path = tmp_path / "app.db"
    db.init_db(db_path)
    db.add_user(db_path, "admin", "admin", auth.hash_password("admin-pass"))
    db.add_user(db_path, "worker", "worker", auth.hash_password("worker-pass"))
    store = rag.VectorStore(tmp_path / "chroma")
    emb = HashEmbedder()
    ctx = service.Context(db_path=db_path, store=store, embedder=emb, llm=FakeLLM(), top_k=4, max_distance=0.9)
    return ctx


@pytest.fixture
def loaded(env):
    """샘플 매뉴얼이 등록된 환경."""
    rag.register_document(env.db_path, env.store, env.embedder, "sample_manual.txt", SAMPLE, "admin")
    return env


@pytest.fixture
def worker_session():
    return auth.new_session("worker", "worker")
