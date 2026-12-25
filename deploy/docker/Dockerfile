# 控制平面统一镜像：四个进程共用同一镜像，仅启动命令不同。
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# 系统依赖：psycopg 需要 libpq，git 用于可能的源码依赖
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 git \
    && rm -rf /var/lib/apt/lists/*

# 先装依赖，利用镜像层缓存
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY alembic.ini ./
COPY migrations ./migrations

# 非 root 运行
RUN useradd --create-home --uid 10001 mtcasp \
    && mkdir -p /data/objects \
    && chown -R mtcasp:mtcasp /app /data
USER mtcasp

ENV MTCASP_STORAGE_LOCAL_ROOT=/data/objects \
    MTCASP_API_HOST=0.0.0.0 \
    MTCASP_API_PORT=8000

EXPOSE 8000

CMD ["python", "-m", "mtcasp.entrypoints.api"]
