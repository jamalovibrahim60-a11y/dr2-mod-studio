@echo off
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (py -3 run.py) else (python run.py)
if errorlevel 1 (
  echo.
  echo If Python was not found, install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup, then run this again.
  pause
)
