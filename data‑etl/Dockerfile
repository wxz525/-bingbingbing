# ETL 批处理镜像：用于在容器内对 MySQL / ClickHouse / MinIO 建表入库。
# 原始数据通过 volume 只读挂载到 /app/data（与 config/config.py 的 DATA_DIR 一致）。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY config ./config
COPY scripts ./scripts
COPY sql ./sql
COPY test ./test

CMD ["python", "scripts/run_all.py"]
