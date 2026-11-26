@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo .venv 가 없습니다. README 의 설치 순서대로 가상환경을 만든 뒤 다시 실행하세요.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" desktop.py
if errorlevel 1 pause
