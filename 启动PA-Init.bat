@echo off
setlocal
cd /d "%~dp0"
title PA-Init v0.1

echo PA-Init launcher
echo Working directory: %CD%
echo.

set "PYTHON="
where python >nul 2>nul
if not errorlevel 1 set "PYTHON=python"

if "%PYTHON%"=="" (
  echo ERROR: Python was not found in PATH.
  echo Install Python 3.12 x64 from https://www.python.org/downloads/windows/
  echo During setup, enable Add python.exe to PATH.
  echo Then close this window and open the launcher again.
  echo.
  pause
  exit /b 1
)

%PYTHON% --version
if errorlevel 1 goto failed

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PYTHON% -m venv .venv
  if errorlevel 1 goto failed
)

echo Installing requirements...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

echo Starting PA-Init...
".venv\Scripts\python.exe" main.py
echo.
echo PA-Init closed. Exit code: %ERRORLEVEL%
pause
exit /b 0

:failed
echo.
echo Startup failed. Copy the error text above and send it to the developer.
pause
exit /b 1
