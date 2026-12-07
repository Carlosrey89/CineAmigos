@echo off
cd /d "%~dp0"
set CINEAMIGOS_HOST=0.0.0.0
set CINEAMIGOS_PORT=5000
python -m pip install -r requirements.txt
python app.py
pause
