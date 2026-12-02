"""입력 검증(질문 길이)과 답변 검증 V1~V5.

V1  형식    : 답변이 비어 있지 않고 너무 짧거나(5자 미만) 너무 길지(1500자 초과) 않다
V2  출처    : [번호] 형태로 근거를 인용했고, 번호가 검색된 참고 문서 범위 안이다
V3  수치    : 답변의 숫자가 참고 문서(또는 질문)에 실제로 있는 값이다
V4  한국어  : 글자 중 한글 비율이 30% 이상이다
V5  근거성  : 답변의 글자쌍 중 50% 이상이 참고 문서에 나온다 (참고 문서와 동떨어진 내용 차단)
"""
import re
from dataclasses import dataclass, field

import config
from errors import AppError

_CITE_RE = re.compile(r"\[(\d+)\]")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
_STEP_RE = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
_NO_ANSWER = ("찾지 못", "알 수 없", "나와 있지 않", "언급되어 있지 않", "매뉴얼에 없", "모릅니다", "확인할 수 없",
              "명시된 바 없", "정보가 없", "포함하지 않", "포함되어 있지 않", "제공되지 않")


def check_question(q):
    """질문 1~500자. 앞뒤 공백은 제거해서 센다."""
    if q is None or not (config.QUESTION_MIN <= len(q.strip()) <= config.QUESTION_MAX):
        raise AppError("E-QA-01")
    return q.strip()


@dataclass
class ValidationResult:
    passed: bool
    failures: dict = field(default_factory=dict)  # {"V3": "이유"}


def _numbers(text):
    return {n.replace(",", "") for n in _NUM_RE.findall(text)}


def _bigrams(text):
    s = re.sub(r"\W+", "", text.lower())
    return {s[i:i + 2] for i in range(len(s) - 1)}


def validate_answer(answer, hits, question=""):
    fails = {}
    a = (answer or "").strip()
    context = "\n".join(h["text"] for h in hits)

    # V1
    if len(a) < 5 or len(a) > 1500:
        fails["V1"] = "답변 길이가 비정상입니다"

    # V2
    cites = [int(x) for x in _CITE_RE.findall(a)]
    if not cites:
        fails["V2"] = "출처 번호([1] 등)가 없습니다"
    elif any(c < 1 or c > len(hits) for c in cites):
        fails["V2"] = "존재하지 않는 출처 번호를 인용했습니다"

    # V3: 인용 표시·목록 번호는 제외하고, 문서나 질문에 없는 숫자를 찾는다
    body = _CITE_RE.sub("", a)
    body = _STEP_RE.sub("", body)
    allowed = _numbers(context) | _numbers(question)
    unknown = sorted(_numbers(body) - allowed)
    if unknown:
        fails["V3"] = "참고 문서에 없는 숫자: " + ", ".join(unknown)

    # V4
    letters = re.findall(r"[A-Za-z가-힣]", a)
    if letters:
        ko = sum(1 for ch in letters if "가" <= ch <= "힣")
        if ko / len(letters) < 0.3:
            fails["V4"] = "한국어 답변이 아닙니다"
    else:
        fails["V4"] = "문자가 없습니다"

    # V5: '찾지 못했다'류의 답변은 근거 검사를 건너뛴다
    if not any(p in a for p in _NO_ANSWER):
        ab = _bigrams(_CITE_RE.sub("", a))
        if ab and len(ab & _bigrams(context)) / len(ab) < 0.5:
            fails["V5"] = "참고 문서와 겹치는 내용이 적습니다"

    return ValidationResult(passed=not fails, failures=fails)


def has_number(text):
    return bool(re.search(r"\d", _CITE_RE.sub("", text)))


# 모델마다 거절 문구가 다르다("알려드릴 수 없습니다", "기재되어 있지 않습니다" 등). 대표 형태를 정규식으로 더 잡는다.
_REFUSAL_RE = re.compile(
    r"(알려|답변|안내|제공|확인|설명|드릴)\s*(드릴\s*|해\s*드릴\s*)?수\s*(가\s*)?없"
    r"|(기재|기술|수록|명시|기록)(되어|돼)?\s*(있지\s*)?(않|없)"
    r"|(문서|매뉴얼|자료|내용)(에서|에는|에|는|이|가)?\s*[^.]{0,20}(없습니다|없으며|없어|않습니다)"
)


def is_refusal(answer):
    """모델이 '문서에 없다'고 스스로 말한 답변인지. 첫 문장에 거절 표현이 있을 때만 본다
    (앞부분에 내용을 답하고 뒤에서 일부만 모른다고 한 답변은 거절로 보지 않는다)."""
    a = _CITE_RE.sub("", (answer or "")).strip()
    first = re.split(r"(?<=[.!?。])\s|\n", a, maxsplit=1)[0]
    return any(p in first for p in _NO_ANSWER) or bool(_REFUSAL_RE.search(first))
