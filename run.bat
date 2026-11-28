@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH.
  echo Install Python 3.11+ or edit this file to point at python.exe.
  pause
  exit /b 1
)

echo Starting AI Ledger ...
python -m tracker serve --open
if errorlevel 1 (
  echo.
  echo The server stopped with an error. Run "python -m tracker scan" to see details.
  pause
)
endlocal
