@echo off
chcp 65001 >nul
cd /d "%~dp0"
call .venv\Scripts\activate.bat
echo ===== %date% %time% 시작 ===== > test_log.txt
python -m pytest -q tests >> test_log.txt 2>&1
echo ===== %date% %time% 끝 ===== >> test_log.txt
echo 완료. test_log.txt 를 확인하세요.
