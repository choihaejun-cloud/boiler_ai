"""프롬프트 구성과 Ollama 호출 (설계서 5.5)."""
import requests

import config
from errors import AppError

SYSTEM_PROMPT = (
    "당신은 보일러 매뉴얼을 잘 아는 AI 어시스턴트입니다. "
    "제공된 [참고 문서]만 근거로 답하고, 없는 내용은 모른다고 솔직히 말하세요. "
    "숫자와 전화번호는 참고 문서의 표기를 그대로 인용하세요. "
    "근거로 쓴 문서의 번호를 문장 끝에 [1]처럼 표시하세요. "
    "한국어로 핵심부터 3문장 이내로 간결하고 실무적으로 작성하세요."
)


def build_context_block(hits):
    lines = []
    for i, h in enumerate(hits, start=1):
        page = f" (p.{h['page']})" if h.get("page", -1) != -1 else ""
        lines.append(f"[{i}] 출처: {h['doc_name']}{page}\n{h['text']}")
    return "\n\n".join(lines)


def build_messages(question, hits, history=None, retry_note=None):
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for m in (history or [])[-config.HISTORY_TURNS * 2:]:
        messages.append({"role": m["role"], "content": m["content"]})
    user = f"[참고 문서]\n{build_context_block(hits)}\n\n[질문]\n{question}"
    if retry_note:
        user += f"\n\n[주의] 이전 답변이 검증을 통과하지 못했습니다: {retry_note}. 참고 문서의 내용만 사용하고 [번호]를 표시해 다시 답하세요."
    messages.append({"role": "user", "content": user})
    return messages


class OllamaClient:
    def __init__(self, url=config.OLLAMA_URL, model=config.LLM_MODEL, temperature=config.LLM_TEMPERATURE,
                 timeout=config.LLM_TIMEOUT):
        self.url, self.model, self.temperature, self.timeout = url.rstrip("/"), model, temperature, timeout

    def ensure_ready(self):
        """Ollama 실행 여부(E-QA-02)와 모델 설치 여부(E-QA-03)를 점검한다."""
        try:
            r = requests.get(f"{self.url}/api/tags", timeout=5)
            r.raise_for_status()
        except requests.RequestException as e:
            raise AppError("E-QA-02", str(e)) from e
        names = [m.get("name", "") for m in r.json().get("models", [])]
        if not any(n == self.model or n.startswith(self.model + ":") or n.split(":")[0] == self.model for n in names):
            raise AppError("E-QA-03", self.model)

    def chat(self, messages):
        try:
            r = requests.post(
                f"{self.url}/api/chat",
                json={"model": self.model, "messages": messages, "stream": False,
                      "options": {"temperature": self.temperature}},
                timeout=self.timeout,
            )
            r.raise_for_status()
            return r.json()["message"]["content"].strip()
        except requests.ConnectionError as e:
            raise AppError("E-QA-02", str(e)) from e
        except (requests.RequestException, KeyError, ValueError) as e:
            raise AppError("E-QA-06", str(e)) from e
