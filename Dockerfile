FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 先装依赖，利用镜像层缓存
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt uvicorn

# 拷贝源码（.dockerignore 已排除 .venv/.env/.security 等）
COPY . .

EXPOSE 8000

# 生产配置通过环境变量注入：DEEPSEEK_API_KEY / ZHIHU_ACCESS_SECRET / APP_ACCESS_TOKEN 等
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]