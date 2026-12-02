@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LOG=eval_log.txt
set LLM_MODEL=qwen3:4b-instruct-2507-q4_K_M
echo ===== %date% %time% 시작 (LLM_MODEL=%LLM_MODEL%) ===== > %LOG%
call .venv\Scripts\activate.bat
python -m pytest -q tests/test_status.py >> %LOG% 2>&1
python evaluate.py >> %LOG% 2>&1
echo ===== 끝 %date% %time% ===== >> %LOG%
echo 완료. eval_log.txt / eval_report.md 를 확인하세요.
