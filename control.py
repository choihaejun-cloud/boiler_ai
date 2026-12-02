"""채팅 문장에서 '제어 요청'을 가려내는 규칙 기반 분류기.

AI 모델에 맡기지 않는다. 오인식으로 설비가 바뀌는 일을 막기 위해, 숫자가 들어 있는
명령문만 제어로 보고 나머지(사용법 질문 등)는 매뉴얼 질의응답으로 넘긴다.
지원하는 제어는 난방수 목표 온도 설정/증감뿐이다.
"""
import re

# 질문·설명 요청이면 제어가 아니다 ("70도로 설정하는 방법 알려줘")
_QUESTION = re.compile(r"어떻게|방법|왜|뭐|무엇|알려|설명|하려면|하면|할 수|수 있|되나|가능|인가|일까|궁금|\?")
_NUM = r"(\d+(?:\.\d+)?)\s*(?:도|℃)"
_UP = r"(?:올려|올리|높여|높이|상승)"
_DOWN = r"(?:내려|내리|낮춰|낮추|낮게|하강)"
_SET = r"(?:설정|맞춰|맞추|바꿔|바꾸|변경|해\s*줘|해라|해\s*주세요|하세요|으로\s*해)"

_ABS = re.compile(_NUM + r"\s*(?:로|으로)\s*(?:" + _SET + "|" + _UP + "|" + _DOWN + ")")
_REL = re.compile(_NUM + r"\s*(?:만\s*|씩\s*)?(" + _UP + "|" + _DOWN + ")")
_REL_NO_NUM = re.compile(_UP + "|" + _DOWN)
_OTHER = re.compile(r"(?:전원|난방|보일러|온수|예약|외출).*(?:켜|꺼|끄|해\s*줘|취소|바꿔|변경)|(?:켜|꺼|끄)\s*(?:줘|주세요)")
_ROOM = re.compile(r"거실|안방|침실|작은방|큰방|방\s*\d|\d\s*번\s*방")
_OBJECT = re.compile(r"온도|난방|보일러|온수|도")


def parse(text):
    """반환 None(제어 아님) 또는
    {"intent": "set", "value": 65.0} / {"intent": "adjust", "delta": +2.0 또는 -2.0} /
    {"intent": "need_value"} (숫자 없는 '올려줘') / {"intent": "unsupported"}"""
    t = text.strip()
    if not t or _QUESTION.search(t):
        return None
    if _ROOM.search(t) and (_REL.search(t) or _ABS.search(t) or _REL_NO_NUM.search(t)):
        return {"intent": "unsupported"}   # 방별 제어는 지원하지 않는다
    m = _REL.search(t)
    if m and not _ABS.search(t):
        delta = float(m.group(1))
        return {"intent": "adjust", "delta": delta if re.fullmatch(_UP, m.group(2)) else -delta}
    m = _ABS.search(t)
    if m:
        return {"intent": "set", "value": float(m.group(1))}
    if _REL_NO_NUM.search(t) and _OBJECT.search(t):
        return {"intent": "need_value"}
    if _OTHER.search(t):
        return {"intent": "unsupported"}
    return None
