@echo off
rem Windows: creates a venv on first run, then opens Tuneget+. Needs Python 3.9+ and ffmpeg on PATH.
cd /d "%~dp0"
if not exist .venv ( py -3 -m venv .venv && .venv\Scripts\pip install -q -r requirements.txt )
if "%~1"=="" ( .venv\Scripts\python -m tuneget ui ) else ( .venv\Scripts\python -m tuneget %* )
