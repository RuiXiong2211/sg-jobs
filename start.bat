@echo off
cd /d "%~dp0"
uv run --no-dev server.py
pause
