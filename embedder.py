"""임베딩. e5(설계서 기준) 또는 모델 없이 동작하는 hash 간이 임베딩."""
import hashlib
import math
import re

import config


class HashEmbedder:
    """글자 n-gram 해시 임베딩. 의미 검색은 약하지만 모델 없이 결정적으로 동작한다 (테스트용)."""

    name = "hash"

    def __init__(self, dim: int = config.EMBED_DIM):
        self.dim = dim

    def _vec(self, text: str):
        text = re.sub(r"\s+", "", text.lower())
        v = [0.0] * self.dim
        for n in (2, 3):
            for i in range(len(text) - n + 1):
                h = int.from_bytes(hashlib.md5(text[i:i + n].encode("utf-8")).digest()[:8], "big")
                v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


class E5Embedder:
    """intfloat/multilingual-e5-small. 질문은 'query: ', 문서는 'passage: ' 접두어를 붙인다."""

    name = "e5"

    def __init__(self, model_name: str = config.EMBED_MODEL):
        from sentence_transformers import SentenceTransformer  # 첫 실행 때 모델을 내려받는다

        self.model = SentenceTransformer(model_name)

    def embed_passages(self, texts):
        return self.model.encode([f"passage: {t}" for t in texts], normalize_embeddings=True).tolist()

    def embed_query(self, text):
        return self.model.encode([f"query: {text}"], normalize_embeddings=True)[0].tolist()


def get_embedder(backend: str = None):
    backend = backend or config.EMBED_BACKEND
    if backend == "hash":
        return HashEmbedder()
    return E5Embedder()
