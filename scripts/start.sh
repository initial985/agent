#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."

if [ ! -d ".venv" ]; then
  echo "[1/3] 创建虚拟环境..."
  python3 -m venv .venv
fi

source .venv/bin/activate

echo "[2/3] 安装依赖..."
python -m pip install --upgrade pip >/dev/null
python -m pip install -r backend/requirements.txt

echo "[3/3] 启动刘看山调解员 http://127.0.0.1:8000"
python -m uvicorn backend.main:app --reload --port 8000