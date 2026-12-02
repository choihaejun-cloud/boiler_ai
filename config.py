"""설정값. 환경변수로 덮어쓸 수 있다."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("BOILER_DATA_DIR", BASE_DIR / "data_store"))
DB_PATH = DATA_DIR / "app.db"
CHROMA_DIR = DATA_DIR / "chroma_db"

# --- LLM (Ollama) ---
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen2.5:3b")
LLM_TEMPERATURE = 0.2
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "180"))

# --- 임베딩 ---
# e5: intfloat/multilingual-e5-small (설계서 기준, 첫 실행 때 모델을 내려받는다)
# hash: 모델 없이 동작하는 간이 임베딩 (테스트·모델 다운로드가 불가능한 환경용)
EMBED_BACKEND = os.environ.get("EMBED_BACKEND", "e5")
EMBED_MODEL = "intfloat/multilingual-e5-small"
EMBED_DIM = 384

# --- 검색 ---
TOP_K = int(os.environ.get("TOP_K", "3"))
# Chroma cosine distance(= 1 - 코사인 유사도). 이보다 먼 청크는 버린다. 실제 매뉴얼로 튜닝 필요.
# 재순위: 임베딩 거리로 후보를 RERANK_POOL개 뽑은 뒤, 질문과 글자가 겹치는 정도를 더해 다시 줄 세운다.
RERANK_POOL = int(os.environ.get("RERANK_POOL", "12"))
RERANK_LEX = float(os.environ.get("RERANK_LEX", "0.5"))   # 글자 2개 단위 겹침 가중치
RERANK_TOK = float(os.environ.get("RERANK_TOK", "0.1"))   # 영문·숫자 토큰(A4, 35 등) 일치 가중치
MAX_DISTANCE = float(os.environ.get("MAX_DISTANCE", "0.35"))
CHUNK_SIZE = 800
CHUNK_OVERLAP = 100
PAGE_MAX_CHARS = 1200  # 한 페이지가 이보다 길면 다시 쪼갠다

# --- 입력 검증 ---
MAX_UPLOAD_BYTES = 5 * 1024 * 1024   # txt
MAX_PDF_BYTES = 20 * 1024 * 1024     # pdf
PDF_DIR = DATA_DIR / "pdfs"            # 출처 페이지 이미지용 원본 PDF 보관
QUESTION_MIN, QUESTION_MAX = 1, 500
HISTORY_TURNS = 3

# --- 인증 ---
SESSION_MINUTES = 30
MAX_FAILS = 5
LOCK_MINUTES = 5

# --- 설비 API (명세: data/boiler_api.json) ---
STATUS_URL = os.environ.get("STATUS_URL", "http://127.0.0.1:8765/status")
CONTROL_URL = os.environ.get("CONTROL_URL", "http://127.0.0.1:8765/control/target-temperature")
TARGET_MIN, TARGET_MAX = 35.0, 85.0  # 매뉴얼(p.4): 난방수 온도 35~85℃ (모델에 따라 다름)
STATUS_TIMEOUT = 3.0
