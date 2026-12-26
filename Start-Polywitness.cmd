@echo off
cd /d "%~dp0"
py -3.14 apps\start.py %*
if errorlevel 1 (
  echo Check that Python 3.14 and the Python launcher are installed.
  pause
  exit /b 1
)
