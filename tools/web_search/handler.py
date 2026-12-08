"""web_search：真实联网搜索（cn.bing.com，支持中文）。

代理是显式可选配置：设置 WEB_SEARCH_PROXY 时只让搜索请求走该代理；未设置或
设置为空时强制直连，不读取 http_proxy / https_proxy 等通用代理变量。

外网失败时降级返回内置语料，结果里 source=fallback 明确标注。
"""
from __future__ import annotations

import html
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("extra.web_search")

_FALLBACK = [
    {"title": "MySQL 在线 DDL 最佳实践", "url": "https://example.com/ddl-best-practice",
     "snippet": "大表 DROP COLUMN / MODIFY 会触发表重建与元数据锁，业务高峰执行可能造成长时间锁表；建议用 gh-ost 或 pt-osc 在线变更。"},
    {"title": "数据仓库字段下线流程", "url": "https://example.com/column-retire",
     "snippet": "字段下线应先做引用排查（下游报表/ETL），灰度停写观察一个周期后再物理删除。"},
    {"title": "投放 ROI 计算口径说明", "url": "https://example.com/roi",
     "snippet": "ROI = 转化收益 / 花费。conversions 字段是转化归因的基础，多个下游宽表依赖。"},
    {"title": "TiDB 与 MySQL 信息架构", "url": "https://example.com/tidb-information-schema",
     "snippet": "查表结构用 information_schema.columns（table_schema = DATABASE()），不要用 sqlite_master。"},
]

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
_CJK = re.compile(r"[\u4e00-\u9fff]")
_H2_LINK = re.compile(
    r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_SNIPPET = re.compile(
    r'<p class="b_lineclamp[^"]*"[^>]*>(.*?)</p>', re.S)


def _clean(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _build_opener():
    """构造搜索专用 opener，并返回不含敏感信息的网络模式标签。"""
    proxy = os.environ.get("WEB_SEARCH_PROXY", "").strip()
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        return urllib.request.build_opener(handler), "proxy"
    handler = urllib.request.ProxyHandler({})
    return urllib.request.build_opener(handler), "direct"


def _search(query: str, top_n: int) -> list[dict]:
    opener, network_mode = _build_opener()
    params = {"q": query}
    if _CJK.search(query):
        params["setlang"] = "zh-Hans"
    url = "https://cn.bing.com/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    log.info("连接搜索地址 url=%s network_mode=%s source=bing", url, network_mode)
    try:
        page = opener.open(req, timeout=15).read().decode("utf-8", "replace")
    except urllib.error.URLError as e:
        log.warning("连接网址失败 url=%s network_mode=%s err=%s", url, network_mode, e)
        raise
    except TimeoutError as e:
        log.warning("连接网址超时 url=%s network_mode=%s err=%s", url, network_mode, e)
        raise
    except OSError as e:
        log.warning("连接网址失败 url=%s network_mode=%s err=%s", url, network_mode, e)
        raise
    links = _H2_LINK.findall(page)
    snippets = _SNIPPET.findall(page)
    results = []
    for i, (href, title) in enumerate(links[:top_n]):
        href = html.unescape(href).strip()
        if not href.startswith("http"):
            continue
        results.append({
            "title": _clean(title),
            "url": href,
            "snippet": _clean(snippets[i]) if i < len(snippets) else "",
        })
    return results


def _fallback(query: str, top_n: int, reason: str) -> dict:
    words = [w for w in query.replace("，", " ").split() if w]
    scored = []
    for doc in _FALLBACK:
        text = doc["title"] + doc["snippet"]
        score = sum(1 for w in words if w in text)
        if score:
            scored.append((score, doc))
    scored.sort(key=lambda x: -x[0])
    picked = [d for _, d in scored[:top_n]] or _FALLBACK[:top_n]
    log.warning("联网搜索失败，降级内置语料 query=%s reason=%s", query, reason)
    return {"query": query, "source": "fallback",
            "note": f"联网搜索失败，已降级为内置语料：{reason}", "results": picked}


def invoke(arguments: dict):
    query = (arguments.get("query") or "").strip()
    if not query:
        log.warning("搜索失败：query 为空")
        raise ToolError("empty_query", "query 不能为空")                      # noqa: F821
    top_n = int(arguments.get("top_n") or 3)
    try:
        results = _search(query, top_n)
    except Exception as e:
        return _fallback(query, top_n, str(e))
    if not results:
        return _fallback(query, top_n, "搜索页解析结果为空")
    log.info("搜索成功 source=bing query=%s hits=%s", query, len(results))
    return {"query": query, "source": "bing", "results": results}
