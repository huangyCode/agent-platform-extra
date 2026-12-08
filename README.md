# agent-platform-extra

工具 / 技能的**实现**都住这里（平台侧只存元数据与引用）。Python / FastAPI。

给其它模块看的对接说明：[`docs/对接文档.md`](docs/对接文档.md)（接口 + 架构）。内部：[`docs/架构设计.md`](docs/架构设计.md)。

一期：invoke 协议细化、manifest 校验、失败文案、联调脚本、沙箱分流（gVisor，不进验收关键路径）。

## 跑起来

```bash
chmod +x scripts/start-extra.sh scripts/curl-extra.sh
./scripts/start-extra.sh          # :8200，自动绕代理
./scripts/curl-extra.sh           # 另开终端，直打 extra 全集
./scripts/curl-extra.sh -v        # 同时打印请求包、响应包
```

`sql_query` 连 **TiDB**（MySQL 协议）。复制 `.env.example` 为 `.env`。用 `TIDB_DB` 指定连接库，`TIDB_DB_ALLOWLIST` 指定允许查询的库（逗号分隔）。不在白名单里的库名会被拒绝。首次查询会自动建库、灌入 `ads_daily` / `user_profile`，验收文案仍是 `ALTER TABLE ads_daily DROP COLUMN conversions`。

`web_search` 访问 DuckDuckGo 轻量搜索页。国内环境在 `.env` 中显式设置
`WEB_SEARCH_PROXY=http://<可达代理地址>:<端口>`；具备公网出口的环境不设置该变量
（或设为空）即强制直连。代码没有默认代理，也不会继承通用的
`http_proxy` / `https_proxy` 环境变量。K8s 中不能把宿主机代理写成 `127.0.0.1`，
除非代理 Sidecar 与 extra 位于同一个 Pod。

或手动：

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd runner && env -u http_proxy -u https_proxy -u all_proxy ../.venv/bin/uvicorn main:app --port 8200
```

## GET /tools ↔ 工具页表单对照

本期工具**手工录入**，不做自动导入。平台从 `GET http://<联调机>:8200/tools` 的 `items[]` 抄：

| GET /tools 字段 | 工具页表单 | 怎么填 |
|---|---|---|
| `name` | 名称 | 原样。给模型看的函数名 |
| `endpoint` | 调用地址 | 前面补主机：`http://<联调机>:8200` + `endpoint`，例如 `http://10.x.x.x:8200/invoke/sql_query` |
| `paramSchema` | 参数格式 | 原样粘贴（已经是 JSON Schema **文本**）。`inputSchema` 是同一份的对象形态 |
| `description` | 描述 | 原样 |
| `sideEffect` | 是否有副作用 | `false` = 查询类；`true` = 会改外部状态。和沙箱不是一回事 |
| `sandbox` | 是否沙箱运行 | 一期演示两个都是 `false` |
| `image` | 容器镜像 | 原样。sandbox=false 时运行时不用它 |

一期先录两条：`sql_query`、`web_search`，都是 `sandbox=false`、`sideEffect=false`。

技能不在本仓库：技能正文在平台数据库（`ap_skill`，页面维护），随快照下发、
worker 本地 read_skill，extra 不感知（下期正文挪 MinIO，也与 extra 无关）。

## worker ↔ extra 工具调用协议

与 `agent-platform-work` README 同一份。

### 请求

```
POST /invoke/{name}
Content-Type: application/json
X-Idempotency-Key: idem_<uuid>    # 仅 sideEffect=true 时 worker 必带；extra 按 (name,key) 缓存成功结果
```

```json
{"arguments": { "...按 inputSchema..." }}
```

超时：**双方都是 30 秒**（环境变量 `INVOKE_TIMEOUT_S`）。worker 的 fetch 先断；extra 自己也切。

### 响应（三种，形状固定）

业务结果一律 HTTP 200，靠 `ok` 区分，好让 worker 把失败喂回模型：

```json
{"ok": true, "result": { }}
{"ok": false, "error": {"code": "readonly_only", "message": "只允许 SELECT 查询，DDL/DML 请走变更单流程", "retryable": false}}
```

实现缺陷才 HTTP 500，`code=internal`，`retryable=true`（只读工具 worker 可自动重试）。

`message` 写完整人话，worker **原样 JSON 喂模型**，不要再包一层。

### 错误码

| code | HTTP | retryable | 何时 |
|---|---|---|---|
| `tool_not_found` | 200 | false | 没有这个工具 |
| `invalid_json` | 200 | false | 请求体不是 JSON 对象 |
| `schema_invalid` | 200 | false | arguments 不符合 inputSchema |
| `empty_sql` / `readonly_only` / `sql_error` | 200 | false | sql_query 业务失败 |
| `tidb_unavailable` | 200 | true | 未配置或连不上 TiDB |
| `empty_query` | 200 | false | web_search 没给 query |
| `timeout` | 200 | true | 进程内执行超过 30s |
| `sandbox_timeout` | 200 | true | 沙箱超过 30s，容器已销毁 |
| `sandbox_unavailable` | 200 | true | 没有 docker / runsc |
| `sandbox_failed` | 200 | true | 容器非 0 退出或输出不是约定 JSON |
| `internal` | 500 | true | handler 未捕获异常 |

### 责任分界

| 主题 | extra | worker |
|---|---|---|
| 超时 | invoke 30s | fetch AbortSignal 30s |
| 重试 | 不重试，只给 `retryable` | 仅 `sideEffect=false` 且 `retryable` 才自动重试 |
| 幂等 | 读 `X-Idempotency-Key`，有副作用时缓存成功结果 | `sideEffect=true` 时发该头 |
| 截断 | 工具自己限行（sql_query 最多 100 行） | 结果超 32KB 截断。一期不做文件页转存 |
| 失败 | 200+ok:false + 人话 message | error JSON 原样当工具结果喂模型 |

## 沙箱分流（并行，不进验收）

`sandbox=false` / `env=plain`：进程内直接调 `handler.invoke`（演示两工具都是这条）。

`sandbox=true` / `env=sbx`：`docker run --rm -i --network=none --runtime=runsc <image>`，stdin 传 arguments，stdout 收 JSON，进程结束即销毁。worker / 网关无感知。

```
# 给某个必须沙箱的工具打镜像（仓库根目录）
docker build -f tools/_sandbox/Dockerfile --build-arg TOOL=sql_query \
  -t registry.internal/tools/sql-query:0.1 .

# 没有现成镜像、只想验证分流时：
SANDBOX_MODE=bind SANDBOX_RUNTIME=runsc   # 把工具目录挂进 python:3.12-slim
SANDBOX_RUNTIME=none                      # 退回普通 runc（仅本机没有 gVisor 时）
```

分流做好后拿 `python_exec` 这类必须沙箱的工具单独验证。主链路不依赖 gVisor。

## 结构

```
tools/<name>/          一个工具 = 一个目录 = 一个可独立打镜像的实现
├── manifest.json      name/description/inputSchema/sideEffect/sandbox/env/image
└── handler.py         invoke(arguments) -> result；业务失败 raise ToolError(...)
tools/_sandbox/        沙箱入口与 Dockerfile
runner/                开发期宿主
scripts/               start-extra.sh / curl-extra.sh / curl-worker.sh
docs/                  一期 3 天计划 + 架构设计
```

## 直打 worker 快照

`../agent-platform-work/examples/snapshot.json` 已指向 `http://127.0.0.1:8200/invoke/...`。

```bash
./scripts/curl-worker.sh
# Word 联调端口是 worker :8300 时：
WORKER_URL=http://127.0.0.1:8300 ./scripts/curl-worker.sh
```

## 单测

```bash
cd runner && ../.venv/bin/python -m unittest test_loader.py test_invoke.py test_sandbox.py test_handlers.py test_idem.py test_quote.py
```

## TODO（非本期）

- mcps/ 第一个样例（本期不做 MCP）
- skills 带 script.py / run_skill（依赖沙箱分流验证完，下期）
- runner 生产化：每目录 CI 构建
