"""LLM 없이 검색 단계만 빠르게 재는 스크립트. 재순위 가중치를 고를 때 쓴다 (실행 1~2분).

  python eval_retrieval.py
각 설정에서 '정답 페이지가 상위 k개 출처 안에 있는 질문 수'를 센다.
"""
import itertools
import json
import tempfile
from pathlib import Path

import config
import db
import rag
from embedder import get_embedder

HERE = Path(__file__).resolve().parent


def main():
    tmp = Path(tempfile.mkdtemp(prefix="boiler_ret_"))
    db_path = tmp / "app.db"
    db.init_db(db_path)
    db.add_user(db_path, "eval", "admin", "x")
    store, emb = rag.VectorStore(tmp / "chroma"), get_embedder()
    manual = HERE / "data" / "rinnai_manual.txt"
    rag.register_document(db_path, store, emb, manual.name, manual.read_bytes(), "eval")
    qs = [q for q in json.loads((HERE / "data" / "eval_questions_real.json").read_text(encoding="utf-8"))
          if q["type"] == "answerable"]
    cache = {q["id"]: store.search(emb.embed_query(q["question"]), 12) for q in qs}

    def hit(q, hits, k):
        want = q["expect_page"] if isinstance(q["expect_page"], list) else [q["expect_page"]]
        return any(h["page"] in want for h in hits[:k])

    print(f"질문 {len(qs)}개 / 청크 {store.count()}개")
    print("lex  tok   hit@3  hit@4  hit@5   (lex=0,tok=0 이 기존 방식)")
    best = None
    for lex, tok in itertools.product([0, 0.25, 0.5, 0.75, 1.0, 1.5], [0, 0.05, 0.1, 0.2]):
        r = {k: sum(hit(q, rag.rerank(q["question"], cache[q["id"]], lex, tok), k) for q in qs) for k in (3, 4, 5)}
        print(f"{lex:<4} {tok:<5} {r[3]:>5}  {r[4]:>5}  {r[5]:>5}")
        if best is None or (r[3], r[4]) > best[0]:
            best = ((r[3], r[4]), lex, tok)
    print("\n가장 좋은 설정(hit@3, hit@4 기준): lex=%s tok=%s -> %s" % (best[1], best[2], best[0]))
    base = {k: sum(hit(q, sorted(cache[q["id"]], key=lambda h: h["distance"]), k) for q in qs) for k in (3, 4, 5)}
    print("기존 방식:", base)
    print("\n못 맞힌 질문(현재 기본값 lex=%s tok=%s, k=%s):" % (config.RERANK_LEX, config.RERANK_TOK, config.TOP_K))
    for q in qs:
        hits = rag.rerank(q["question"], cache[q["id"]])[:config.TOP_K]
        if not hit(q, hits, config.TOP_K):
            print(" ", q["id"], q["question"], "-> 출처 페이지", [h["page"] for h in hits], "정답", q["expect_page"])


if __name__ == "__main__":
    main()
