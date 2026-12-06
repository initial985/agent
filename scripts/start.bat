@echo off
chcp 65001 >nul
cd /d "%~dp0\.."

if not exist ".venv" (
  echo [1/3] 创建虚拟环境...
  python -m venv .venv
)

echo [2/3] 安装依赖...
call ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
call ".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt

echo [3/3] 启动刘看山调解员 http://127.0.0.1:8000
call ".venv\Scripts\python.exe" -m uvicorn backend.main:app --reload --port 8000