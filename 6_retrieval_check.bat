@echo off
chcp 65001 >nul
cd /d "%~dp0"
call .venv\Scripts\activate.bat
echo ===== %date% %time% 시작 ===== > retrieval_log.txt
python eval_retrieval.py >> retrieval_log.txt 2>&1
echo ===== %date% %time% 끝 ===== >> retrieval_log.txt
echo 완료. retrieval_log.txt 를 확인하세요.
