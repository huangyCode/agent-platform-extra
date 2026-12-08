# 构建（extra 仓库根目录）：docker build -f tools/python_exec/Dockerfile -t agent-tools/python-exec:0.1 .
FROM python:3.13-slim-bookworm
WORKDIR /app
COPY runner/errors.py /app/errors.py
COPY tools/_sandbox/entrypoint.py /app/entrypoint.py
COPY tools/python_exec/handler.py /tool/handler.py
COPY tools/python_exec/manifest.json /tool/manifest.json
COPY tools/python_exec/shop.py /usr/local/lib/python3.13/site-packages/shop.py
ENV TOOL_DIR=/tool PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
ENTRYPOINT ["python", "/app/entrypoint.py"]
