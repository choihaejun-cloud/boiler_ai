@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LOG=setup_log.txt
echo ===== %date% %time% 시작 ===== > %LOG%
echo [python] >> %LOG%
where python >> %LOG% 2>&1
python --version >> %LOG% 2>&1
echo [venv 생성] >> %LOG%
if not exist .venv\Scripts\python.exe python -m venv .venv >> %LOG% 2>&1
call .venv\Scripts\activate.bat
echo [pip install] >> %LOG%
python -m pip install -r requirements.txt >> %LOG% 2>&1
echo [pytest] >> %LOG%
python -m pytest -q tests >> %LOG% 2>&1
echo [ollama] >> %LOG%
ollama list >> %LOG% 2>&1
echo [seed-demo] >> %LOG%
python manage.py seed-demo >> %LOG% 2>&1
echo ===== 끝 %date% %time% ===== >> %LOG%
echo 완료. setup_log.txt 를 확인하세요.
