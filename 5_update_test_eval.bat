@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LOG=update_log.txt
set LLM_MODEL=qwen3:4b-instruct-2507-q4_K_M
echo ===== %date% %time% 시작 ===== > %LOG%
call .venv\Scripts\activate.bat
echo [pip install] >> %LOG%
python -m pip install -r requirements.txt >> %LOG% 2>&1
echo [pytest] >> %LOG%
python -m pytest -q tests >> %LOG% 2>&1
echo [evaluate: 실제 매뉴얼 22문항] >> %LOG%
python evaluate.py >> %LOG% 2>&1
echo ===== %date% %time% 끝 ===== >> %LOG%
echo 완료. update_log.txt / eval_report.md 를 확인하세요.
