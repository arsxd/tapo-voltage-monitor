@echo off
rem Windows helper: starts the monitor + dashboard and opens the browser.
rem Requires TAPO_EMAIL / TAPO_PASSWORD to be set (see README).
cd /d "%~dp0"
start "tapo-monitor" python monitor.py
start "tapo-dashboard" python dashboard.py
timeout /t 2 /nobreak >nul
start http://localhost:8765
