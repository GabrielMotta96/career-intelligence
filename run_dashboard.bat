@echo off
rem Double-click to open the Career Intelligence dashboard (local only, http://127.0.0.1:8501).
rem Close this window (or press Ctrl+C in it) to stop the dashboard.
cd /d "%~dp0"
if not exist ".venv\Scripts\streamlit.exe" (
  echo The virtual environment is missing. See README "Running locally".
  pause
  exit /b 1
)
start "" http://127.0.0.1:8501
".venv\Scripts\streamlit.exe" run dashboard\app.py --server.port 8501
pause
