# Boiler AI Assistant

보일러 매뉴얼(txt, pdf)을 근거로 답하고 출처(문서명·페이지, PDF가 있으면 원본 페이지 이미지) 를 함께 보여주는 RAG 챗봇.
로그인/권한, 답변 검증(V1~V5), 설비 상태 조회, 채팅과 버튼으로 하는 목표 온도 설정(관리자, 확인 단계 포함), 질의응답·감사 로그를 포함한다.

```
질문 → 제어 요청이면(규칙 분류) → 관리자 확인 후 설비 API 호출
     → 아니면 입력 검증 → 임베딩 → Chroma 검색(후보 12개, 거리 필터, 글자 겹침 재순위, 상위 3개) → 프롬프트 → Ollama(qwen2.5:3b)
     → V1~V5 검증 → (실패 시 1회 재생성) → 안전 응답 → chat_log 저장
```

## 1. 설치 (Windows 기준)

1. Python 3.10+ 설치
2. Ollama 설치 후 모델 받기: `ollama pull qwen2.5:3b`  (Ollama 앱/서비스가 켜져 있어야 함)
3. 터미널에서 이 폴더로 이동:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
   (첫 실행 때 임베딩 모델 `intfloat/multilingual-e5-small` 을 내려받는다. 인터넷 필요, 수백 MB)

## 2. 실행

Windows 에서는 폴더의 배치 파일로 한 번에 실행할 수 있다:
`1_setup_and_test.bat` (설치+테스트, 로그 setup_log.txt) → `2_evaluate.bat` (실측 평가, eval_report.md) → `3_run_app.bat` (앱 실행, http://localhost:8501).
코드를 업데이트한 뒤에는 `5_update_test_eval.bat` (패키지 설치 + 테스트 + 실제 매뉴얼 평가, 로그 update_log.txt).
배치 파일의 `LLM_MODEL` 값을 본인 PC에 설치된 Ollama 모델 이름으로 바꿔야 한다 (`ollama list` 로 확인).

직접 실행하려면:

```
python manage.py seed-demo            # 데모 계정: admin/admin1234!, worker/worker1234!  (실사용 전 반드시 교체)
python manage.py add-doc data\rinnai_manual.txt   # 린나이 각방온도조절 매뉴얼 등록(시연 준비용)
python manage.py add-user hong admin  # 계정 추가 (worker | admin), 비밀번호는 입력창에서 받음
python mock_boiler_api.py             # (다른 터미널) 가짜 보일러 상태 API: http://127.0.0.1:8765/status
streamlit run app.py
```

- `admin` 로그인 → 사이드바에서 매뉴얼 업로드(txt 5MB, pdf 20MB 이하) → 질문
- `worker`(일반 사용자) 는 질문/설비 조회만 가능. 업로드·삭제·로그 조회·온도 설정은 admin 전용.
- 매뉴얼 페이지 표시는 `[p.3]`, `--- 3 페이지 ---`, `<<<PAGE:3>>>` 형식을 읽는다. PDF는 쪽마다 자동으로 붙인다.
- 같은 이름(확장자 제외)의 txt가 이미 있는 상태에서 PDF를 올리면 색인하지 않고 출처 페이지 이미지용으로만 연결한다. 이때 txt의 페이지 번호가 PDF의 실제 쪽 번호와 같아야 이미지가 맞는다.
- PDF의 표는 글자 순서가 뒤섞여 나올 수 있다. 표가 중요한 매뉴얼은 정리한 txt를 쓰고 PDF는 이미지용으로 연결하는 편이 낫다.
- 실제 보일러 API가 있으면 `STATUS_URL` 환경변수로 주소를 바꾼다 (조회는 GET, 목표 온도 설정은 POST `CONTROL_URL`). API 명세는 `data/boiler_api.json`. 온도 설정은 관리자만, 35~85 ℃(매뉴얼의 난방수 온도 범위), 결과는 감사 기록에 남는다.
- 채팅 제어: 관리자가 "난방수 온도 60도로 설정해줘", "온도 2도 올려줘"처럼 입력하면 규칙 분류기(`control.py`)가 알아보고 확인 버튼을 띄운다. 버튼을 눌러야만 API가 호출되고, 120초가 지나면 무효다. 일반 사용자의 제어 요청은 거부(E-AUTH-04)하고 기록한다. 방별 제어, 전원, 예약, 외출은 지원하지 않는다. 사용법 질문("온도 설정하는 방법 알려줘")은 제어가 아니라 매뉴얼 질의로 처리한다.

## 3. 테스트와 실제 평가

```
pytest -q tests                       # 151개: 로그인·잠금, 문서 등록/롤백, PDF, 검증 V1~V5, QA 흐름, 설비 API, 채팅 제어, 통합, 화면
python eval_retrieval.py              # LLM 없이 검색만 측정(1~2분): 재순위 가중치 선택용
python evaluate.py                    # 실제 매뉴얼(data/rinnai_manual.txt) 22문항, 실제 Ollama + e5 -> eval_report.md / .json
python evaluate.py --manual 내매뉴얼.txt --questions 내질문.json --max-distance 0.4
```

중요: `pytest` 는 가짜 LLM과 해시 임베딩으로 *프로그램 로직* 만 검증한다.
답변 품질·검색 정확도는 `evaluate.py` 로 직접 재야 하며, `MAX_DISTANCE`(기본 0.35)는 실제 매뉴얼로 조정해야 한다
(너무 작으면 "찾지 못했습니다"가 늘고, 너무 크면 엉뚱한 근거가 섞인다).

## 4. 답변 검증 V1~V5 (이 프로젝트의 정의)

| 코드 | 내용 |
|---|---|
| V1 | 답변 길이 5~1500자 |
| V2 | `[n]` 출처 표기가 있고 검색된 근거 번호 범위 안 |
| V3 | 답변의 숫자가 근거 문서(또는 질문)에 실제로 있음 |
| V4 | 한글 비율 0.3 이상 |
| V5 | 근거 문서와의 글자 bigram 겹침 0.5 이상 ("찾지 못" 류 답변은 건너뜀) |

수치가 들어간 답변에는 "원문을 확인하세요" 안내가 붙는다.

## 5. 설정 (환경변수)

`BOILER_DATA_DIR`, `OLLAMA_URL`, `LLM_MODEL`, `EMBED_BACKEND`(e5|hash), `TOP_K`(기본 3), `RERANK_POOL`, `RERANK_LEX`, `RERANK_TOK`, `MAX_DISTANCE`, `STATUS_URL`, `CONTROL_URL`, `LLM_TIMEOUT`

## 6. 파일 구성

`app.py` 화면 · `service.py` 채팅 처리(handle_message, confirm_control)와 질의응답 흐름(handle_question) · `control.py` 제어 요청 분류 · `rag.py` 청킹/검색/문서 등록 · `validators.py` V1~V5 ·
`llm_client.py` Ollama · `auth.py` 로그인/세션/잠금 · `db.py` SQLite · `status.py` 설비 조회 ·
`mock_boiler_api.py` 모의 API · `errors.py` 오류 코드 · `evaluate.py` 실측 평가

## 7. 한계

- PDF는 글자가 있는 PDF만 읽는다(스캔본은 E-DOC-09). 페이지 번호는 표식이 있어야 출처에 표시된다.
- 3B급 로컬 모델이라 표/복잡한 절차 설명은 부정확할 수 있음 → 출처 확인 안내와 검증으로 보완.
- 설비 연동은 모의 API만 구현(조회, 난방수 목표 온도 설정). 실제 설비 연결은 안 했다.
- 채팅 제어 분류는 규칙 기반이라 말투가 특이하면 못 알아볼 수 있다(그 경우 매뉴얼 질의로 처리되고 설비는 바뀌지 않는다).
