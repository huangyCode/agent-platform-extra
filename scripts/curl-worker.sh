#!/usr/bin/env bash
# 直打 worker 的快照样例（不经网关）。需 extra :8200 已起，worker 已起。
# 仓库默认 PORT=8100；Word 联调约定 :8300。用 WORKER_URL 覆盖。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SNAP="$ROOT/agent-platform-work/examples/snapshot.json"
if [[ ! -f "$SNAP" ]]; then
  echo "找不到 $SNAP" >&2
  exit 1
fi
WORKER="${WORKER_URL:-http://127.0.0.1:8100}"
echo "POST $WORKER/v1/chat/completions  snapshot=$SNAP"
exec env -u http_proxy -u https_proxy -u all_proxy \
  curl -N --noproxy '*' "$WORKER/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d @"$SNAP"
