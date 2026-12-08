# extra 工具宿主：FastAPI / uvicorn，端口 8200。
# 不要把 .env 打进镜像——运行时由 K8s ConfigMap + Secret 注入。
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 65532 --shell /usr/sbin/nologin nonroot

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY runner/ /app/runner/
COPY tools/ /app/tools/

WORKDIR /app/runner
ENV PYTHONUNBUFFERED=1 \
    PORT=8200 \
    INVOKE_TIMEOUT_S=30

EXPOSE 8200
USER nonroot:nonroot
CMD ["sh", "-c", "python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8200}"]
