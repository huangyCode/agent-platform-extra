# 在仓库根目录构建某一个工具镜像（handler 代码不变）：
#   docker build -f tools/_sandbox/Dockerfile --build-arg TOOL=sql_query \
#     -t registry.internal/tools/sql-query:0.1 .
#
# 沙箱工具才会被 runner 用 docker run --runtime=runsc 拉起。
# 一期演示的 sql_query / web_search 是 sandbox=false，不走这条路径。

ARG TOOL
FROM python:3.12-slim
ARG TOOL
WORKDIR /app
COPY runner/errors.py /app/errors.py
COPY tools/_sandbox/entrypoint.py /app/entrypoint.py
COPY tools/${TOOL}/handler.py /tool/handler.py
COPY tools/${TOOL}/manifest.json /tool/manifest.json
ENV TOOL_DIR=/tool
ENTRYPOINT ["python", "/app/entrypoint.py"]
