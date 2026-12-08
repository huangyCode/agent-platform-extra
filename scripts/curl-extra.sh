#!/usr/bin/env bash
# 直打 extra 的 curl 全集。服务需已在 :8200。全部绕代理。
#   ./scripts/curl-extra.sh           # 只打印 OK/FAIL
#   ./scripts/curl-extra.sh -v        # 同时打印请求包、响应包
set -euo pipefail
BASE="${EXTRA_URL:-http://127.0.0.1:8200}"
CURL=(curl --noproxy '*' -sS)
VERBOSE=0

usage() {
  cat <<'EOF'
用法: ./scripts/curl-extra.sh [-v|--verbose]
  -v, --verbose   打印每条用例的请求包和响应包
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -v|--verbose) VERBOSE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $1" >&2; usage; exit 1 ;;
  esac
done

fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "OK   $*"; }

pretty() {
  python3 -c 'import json,sys
raw=sys.stdin.read()
try:
    print(json.dumps(json.loads(raw), ensure_ascii=False, indent=2))
except Exception:
    sys.stdout.write(raw if raw.endswith("\n") else raw + "\n")'
}

show() {
  local method="$1" path="$2" req="${3-}" resp="$4"
  [[ "$VERBOSE" == 1 ]] || return 0
  {
    echo "----- 请求 -----"
    echo "$method $BASE$path HTTP/1.1"
    if [[ -n "$req" ]]; then
      echo "Content-Type: application/json"
      echo
      printf '%s\n' "$req"
    fi
    echo "----- 响应 -----"
    printf '%s' "$resp" | pretty
    echo "----------------"
  } >&2
}

get() {
  local path="$1" out
  out="$("${CURL[@]}" "$BASE$path")"
  show GET "$path" "" "$out"
  printf '%s' "$out"
}

post() {
  local path="$1" json="$2" out
  out="$("${CURL[@]}" -X POST "$BASE$path" -H "Content-Type: application/json" -d "$json")"
  show POST "$path" "$json" "$out"
  printf '%s' "$out"
}

check() {
  local desc="$1" body="$2" py="$3"
  python3 -c "$py" <<<"$body" || fail "$desc: $body"
  pass "$desc"
}

echo "== healthz =="
out="$(get /healthz)"
check "healthz" "$out" 'import json,sys; d=json.load(sys.stdin); assert d.get("status")=="ok" and "sql_query" in d.get("tools",[])'

echo "== GET /tools =="
out="$(get /tools)"
check "GET /tools" "$out" '
import json,sys
items=json.load(sys.stdin)["items"]
by={i["name"]:i for i in items}
assert "sql_query" in by and "web_search" in by
assert by["sql_query"]["sandbox"] is False and by["web_search"]["sandbox"] is False
assert by["sql_query"]["sideEffect"] is False
assert by["sql_query"]["endpoint"]=="/invoke/sql_query"
assert "paramSchema" in by["sql_query"]
'

echo "== invoke sql_query 成功 =="
out="$(post /invoke/sql_query '{"arguments":{"sql":"SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()"}}')"
check "sql_query SELECT" "$out" '
import json,sys
d=json.load(sys.stdin)
assert d["ok"] is True, d
rows=d["result"]["rows"]
assert any("ads_daily" in (r if isinstance(r,str) else str(r[0])) for r in rows)
'

echo "== invoke sql_query 业务失败（非 SELECT） =="
out="$(post /invoke/sql_query '{"arguments":{"sql":"ALTER TABLE ads_daily DROP COLUMN conversions"}}')"
check "sql_query readonly_only" "$out" '
import json,sys
d=json.load(sys.stdin)
assert d["ok"] is False
assert d["error"]["code"]=="readonly_only"
assert d["error"]["retryable"] is False
assert "SELECT" in d["error"]["message"]
'

echo "== invoke sql_query 缺参 =="
out="$(post /invoke/sql_query '{"arguments":{}}')"
check "sql_query schema_invalid" "$out" '
import json,sys
d=json.load(sys.stdin)
assert d["ok"] is False and d["error"]["code"]=="schema_invalid"
'

echo "== invoke 不存在的工具 =="
out="$(post /invoke/no_such_tool '{"arguments":{}}')"
check "tool_not_found" "$out" '
import json,sys
d=json.load(sys.stdin)
assert d["ok"] is False and d["error"]["code"]=="tool_not_found"
'

echo "== invoke web_search 成功 =="
out="$(post /invoke/web_search '{"arguments":{"query":"DROP COLUMN conversions ROI"}}')"
check "web_search" "$out" '
import json,sys
d=json.load(sys.stdin)
assert d["ok"] is True
assert d["result"]["results"]
'

echo "== invoke 非法 JSON =="
out="$(post /invoke/sql_query "not-json")"
check "invalid_json" "$out" '
import json,sys
d=json.load(sys.stdin)
assert d["ok"] is False and d["error"]["code"]=="invalid_json"
'

echo
echo "全部通过。工具页抄录："
echo "  sql_query  -> $BASE/invoke/sql_query"
echo "  web_search -> $BASE/invoke/web_search"
