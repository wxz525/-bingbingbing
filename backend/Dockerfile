# FastAPI 后端镜像：仅包含 backend/ 代码与运行时依赖。
# 数据（./data）通过 volume 只读挂载，SQLite 索引缓存写入 /app/cache。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UVICORN_WORKERS=4

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN mkdir -p /app/cache

EXPOSE 8000

# 多 worker 规避 SQLite 查询在单进程 GIL 下的串行化（perf/README.md 有实测对比）。
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS}"]
