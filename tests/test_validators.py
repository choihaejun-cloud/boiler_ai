import pytest

import validators as v
from errors import AppError

HITS = [{"text": "서비스 센터 전화번호는 1588-0000입니다. 상담 시간은 평일 오전 9시부터 오후 6시까지입니다.", "doc_name": "m.txt", "page": 6, "distance": 0.5},
        {"text": "E02: 과열 감지. 배관 온도가 90℃를 넘었습니다. 전원을 끄고 30분 뒤에 다시 켜 보세요.", "doc_name": "m.txt", "page": 5, "distance": 0.6}]


@pytest.mark.parametrize("q", ["", "   ", None, "가" * 501])
def test_question_rejected(q):
    with pytest.raises(AppError) as e:
        v.check_question(q)
    assert e.value.code == "E-QA-01"


@pytest.mark.parametrize("q", ["가", "가" * 500, "  온도 설정은?  "])
def test_question_accepted(q):
    assert v.check_question(q) == q.strip()


def test_question_length_counts_spaces_inside():
    assert len(v.check_question("가 " * 249 + "가")) == 499


def test_good_answer_passes():
    r = v.validate_answer("서비스 센터 전화번호는 1588-0000입니다 [1]", HITS, "서비스 센터 전화번호 알려줘")
    assert r.passed, r.failures


def test_v1_empty_and_too_long():
    assert "V1" in v.validate_answer("", HITS).failures
    assert "V1" in v.validate_answer("가" * 1501 + "[1]", HITS).failures


def test_v2_missing_and_out_of_range_citation():
    assert "V2" in v.validate_answer("서비스 센터 전화번호는 1588-0000입니다", HITS).failures
    assert "V2" in v.validate_answer("서비스 센터 전화번호는 1588-0000입니다 [3]", HITS).failures


def test_v3_number_not_in_context():
    r = v.validate_answer("서비스 센터 전화번호는 1588-9999입니다 [1]", HITS)
    assert "V3" in r.failures and "9999" in r.failures["V3"]


def test_v3_numbers_from_question_are_allowed():
    r = v.validate_answer("90℃를 넘으면 전원을 끄고 30분 뒤에 다시 켜세요 [2]", HITS, "온도가 90도 넘으면?")
    assert r.passed, r.failures


def test_v3_ignores_citation_and_list_numbers():
    r = v.validate_answer("1. 전원을 끄세요 [2]\n2. 30분 뒤에 다시 켜세요 [2]", HITS)
    assert "V3" not in r.failures


def test_v4_non_korean():
    r = v.validate_answer("The service center phone number is on page six [1]", HITS)
    assert "V4" in r.failures


def test_v5_unrelated_content():
    r = v.validate_answer("피자는 오븐에서 구우면 바삭하고 맛있게 완성됩니다 [1]", HITS)
    assert "V5" in r.failures


def test_v5_skipped_for_dont_know_answer():
    r = v.validate_answer("매뉴얼에서 해당 내용을 찾지 못했습니다 [1]", HITS)
    assert "V5" not in r.failures


def test_has_number_ignores_citation_marks():
    assert v.has_number("전화번호는 1588-0000입니다 [1]")
    assert not v.has_number("전원을 껐다가 켜세요 [1]")
