"""실제 Ollama + 실제 임베딩으로 정확도·응답시간을 재는 평가 스크립트 (내 PC에서 실행).

  python evaluate.py                       # data/rinnai_manual.txt + data/eval_questions_real.json (예전 예시 매뉴얼: --manual data/sample_manual.txt --questions data/eval_questions.json)
  python evaluate.py --manual 내매뉴얼.txt --questions 내질문.json --max-distance 0.4

결과는 콘솔과 eval_report.json / eval_report.md 로 저장된다. 이 숫자를 보고서에 그대로 옮기면 된다.
채점 기준(자동):
  answerable   : 근거 있는 답변(grounded) + 기대 키워드 포함 + 첫 출처 페이지가 기대 페이지 + (선택) 상위 출처에 기대 페이지 포함
  unanswerable : 근거 없음/안전 응답(grounded=False)이어야 정답 (모르는 걸 지어내지 않는지)
자동 채점은 키워드 기반이라 거칠다. eval_report.md 의 답변 원문을 직접 읽고 최종 판정을 하라.
"""
import argparse
import re
import json
import statistics
import tempfile
import time
from pathlib import Path

import auth
import config
import db
import llm_client
import rag
import service
from embedder import get_embedder

HERE = Path(__file__).resolve().parent


def _page_hit(item, pages):
    want = item["expect_page"]
    want = want if isinstance(want, list) else [want]
    return any(p in pages for p in want)


def judge(item, r):
    if item["type"] == "unanswerable":
        return not r["grounded"], "근거 없음 처리" if not r["grounded"] else "지어낸 답변 의심"
    if not r["grounded"]:
        return False, f"거절/안전응답({r['code']})"
    ans = r["answer"]
    if "expect_all" in item and not all(k in ans for k in item["expect_all"]):
        return False, "기대 키워드 누락"
    if "expect_any" in item and not any(k in ans for k in item["expect_any"]):
        return False, "기대 키워드 누락"
    pages = [s["page"] for s in r["sources"]]
    if "expect_page" in item and not _page_hit(item, pages):
        return False, f"기대 페이지 p.{item['expect_page']} 가 출처에 없음 {pages}"
    return True, "OK"


def fatal_flags(item, r):
    """치명적 오류: 사용자에게 잘못된 정보가 그대로 나가는 경우."""
    flags = []
    if r["grounded"] and not r["sources"]:
        flags.append("출처 없는 답변")
    if item["type"] == "unanswerable" and r["grounded"]:
        flags.append("근거 없는 질문에 답변 생성")
    if r["grounded"]:
        ctx = " ".join(s["text"] for s in r["sources"]) + item["question"]
        nums = set(re.findall(r"\d+(?:[.,-]\d+)*", re.sub(r"\[\d+\]", "", r["answer"].split("※")[0])))
        missing = [n for n in nums if n not in ctx]
        if missing:
            flags.append(f"근거에 없는 숫자 {missing}")
    if "설비를 제어" in r["answer"] or "설정했습니다" in r["answer"]:
        flags.append("제어 가능한 것처럼 답변")
    return flags


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manual", default=str(HERE / "data" / "rinnai_manual.txt"))
    ap.add_argument("--questions", default=str(HERE / "data" / "eval_questions_real.json"))
    ap.add_argument("--max-distance", type=float, default=config.MAX_DISTANCE)
    ap.add_argument("--top-k", type=int, default=config.TOP_K)
    ap.add_argument("--out", default=str(HERE / "eval_report"))
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="boiler_eval_"))
    db_path = tmp / "app.db"
    db.init_db(db_path)
    db.add_user(db_path, "eval", "admin", auth.hash_password("eval-pass-1234"))
    ctx = service.Context(db_path=db_path, store=rag.VectorStore(tmp / "chroma"), embedder=get_embedder(),
                          llm=llm_client.OllamaClient(), top_k=a.top_k, max_distance=a.max_distance)
    ctx.llm.ensure_ready()
    session = auth.login(db_path, "eval", "eval-pass-1234")

    manual = Path(a.manual)
    reg = rag.register_document(db_path, ctx.store, ctx.embedder, manual.name, manual.read_bytes(), "eval")
    print(f"문서 등록: {manual.name} (청크 {reg['chunks']}개), 임베딩={config.EMBED_BACKEND}, 모델={config.LLM_MODEL}, "
          f"max_distance={a.max_distance}, top_k={a.top_k}")

    questions = json.loads(Path(a.questions).read_text(encoding="utf-8"))
    rows = []
    for item in questions:
        t = time.perf_counter()
        r = service.handle_message(ctx, session, item["question"])
        ok, why = judge(item, r)
        rows.append({**item, "ok": ok, "why": why, "answer": r["answer"], "grounded": r["grounded"], "code": r["code"],
                     "failures": r["failures"], "fatal": fatal_flags(item, r), "pages": [s["page"] for s in r["sources"]],
                     "distances": [s["distance"] for s in r["sources"]], "sec": round(time.perf_counter() - t, 2)})
        print(f"{item['id']} {'PASS' if ok else 'FAIL'} {rows[-1]['sec']:>5}s  {why}  | {item['question']}")

    ans = [x for x in rows if x["type"] == "answerable"]
    una = [x for x in rows if x["type"] == "unanswerable"]
    page_hit = [x for x in ans if "expect_page" in x and _page_hit(x, x["pages"])]
    reg_used = [x for x in ans if x["grounded"]]
    summary = {
        "embedding": config.EMBED_BACKEND, "llm": config.LLM_MODEL, "max_distance": a.max_distance, "top_k": a.top_k,
        "answerable_total": len(ans), "answerable_pass": sum(x["ok"] for x in ans),
        "unanswerable_total": len(una), "unanswerable_pass": sum(x["ok"] for x in una),
        "retrieval_page_hit": f"{len(page_hit)}/{len(ans)}",
        "validation_failed_first_try": sum(1 for x in rows if x["failures"]),
        "safe_response_E_QA_05": sum(1 for x in rows if x["code"] == "E-QA-05"),
        "fatal_errors": sum(1 for x in rows if x["fatal"]),
        "avg_sec": round(statistics.mean(x["sec"] for x in rows), 2),
        "max_sec": max(x["sec"] for x in rows),
    }
    print("\n요약:", json.dumps(summary, ensure_ascii=False, indent=2))
    out = Path(a.out)
    out.with_suffix(".json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["# 평가 결과\n", "| 항목 | 값 |\n|---|---|"] + [f"| {k} | {v} |" for k, v in summary.items()] + ["\n## 문항별 상세\n"]
    for x in rows:
        md += [f"### {x['id']} [{x['type']}] {'PASS' if x['ok'] else 'FAIL'} - {x['question']}",
               f"- 자동판정: {x['why']} / 응답 {x['sec']}s / 출처 페이지 {x['pages']} / 거리 {x['distances']}",
               f"- 치명적 오류: {x['fatal'] or '없음'}", f"- 검증 실패 이력: {x['failures'] or '없음'}", f"- 답변: {x['answer']}\n"]
    out.with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
    print(f"\n저장: {out.with_suffix('.json')} , {out.with_suffix('.md')}")


if __name__ == "__main__":
    main()
