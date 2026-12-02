@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LLM_MODEL=qwen3:4b-instruct-2507-q4_K_M
call .venv\Scripts\activate.bat
python manage.py add-doc data\rinnai_manual.txt
start "mock-api" cmd /k python mock_boiler_api.py
start "" http://localhost:8501
streamlit run app.py --server.headless true --server.port 8501
