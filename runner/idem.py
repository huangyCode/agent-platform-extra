"""副作用工具的幂等缓存（二期 T5）。

worker 对有副作用的工具调用带 X-Idempotency-Key（= idem_ + sha256(runId:toolCallId) 前 32 位，
同一次逻辑调用重试时不变）。这里按 (工具名, 幂等键) 记账：

    begin()   → hit：之前成功过，直接返回上次结果，不再执行
              → busy：同一个键正在执行（并发重复请求），让调用方稍后用同一个键重试
              → acquired：抢到执行权，去执行
    save()    → 成功结果存 24 小时，同时释放执行权
    release() → 失败时只释放执行权，不存结果（允许用同一个键重试）

REDIS_URL 配了就用 Redis（多副本共享、重启不丢；执行权用 SET NX 原子占位），
没配回退进程内存（单副本开发用，重启即丢）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

log = logging.getLogger("extra.idem")

RESULT_TTL_S = int(os.environ.get("IDEM_TTL_S", str(24 * 3600)))
# 执行权的占位时长：要大于单次执行上限（INVOKE_TIMEOUT_S），进程崩了占位也会自动过期
LOCK_TTL_S = int(os.environ.get("IDEM_LOCK_TTL_S", "120"))
PREFIX = os.environ.get("IDEM_KEY_PREFIX", "ap:idem:")


class _MemoryBackend:
    name = "memory"

    def __init__(self) -> None:
        self._results: dict[str, tuple[float, dict[str, Any]]] = {}
        self._locks: dict[str, float] = {}
        self._mu = threading.Lock()

    def begin(self, key: str) -> tuple[str, dict[str, Any] | None]:
        now = time.time()
        with self._mu:
            hit = self._results.get(key)
            if hit and hit[0] > now:
                return "hit", hit[1]
            lock_until = self._locks.get(key)
            if lock_until and lock_until > now:
                return "busy", None
            self._locks[key] = now + LOCK_TTL_S
            return "acquired", None

    def save(self, key: str, result: dict[str, Any]) -> None:
        with self._mu:
            self._results[key] = (time.time() + RESULT_TTL_S, result)
            self._locks.pop(key, None)

    def release(self, key: str) -> None:
        with self._mu:
            self._locks.pop(key, None)


class _RedisBackend:
    name = "redis"

    def __init__(self, url: str) -> None:
        import redis  # 只在配了 REDIS_URL 时才需要这个依赖

        self._r = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
        self._r.ping()

    def begin(self, key: str) -> tuple[str, dict[str, Any] | None]:
        raw = self._r.get(PREFIX + "res:" + key)
        if raw is not None:
            return "hit", json.loads(raw)
        if self._r.set(PREFIX + "lock:" + key, "1", nx=True, ex=LOCK_TTL_S):
            # 抢锁和查结果之间可能有别的请求刚写完结果：再查一次
            raw = self._r.get(PREFIX + "res:" + key)
            if raw is not None:
                self._r.delete(PREFIX + "lock:" + key)
                return "hit", json.loads(raw)
            return "acquired", None
        return "busy", None

    def save(self, key: str, result: dict[str, Any]) -> None:
        pipe = self._r.pipeline()
        pipe.set(PREFIX + "res:" + key, json.dumps(result, ensure_ascii=False), ex=RESULT_TTL_S)
        pipe.delete(PREFIX + "lock:" + key)
        pipe.execute()

    def release(self, key: str) -> None:
        self._r.delete(PREFIX + "lock:" + key)


def _make_backend():
    url = os.environ.get("REDIS_URL", "").strip()
    if url:
        try:
            b = _RedisBackend(url)
            log.info("幂等缓存使用 Redis")
            return b
        except Exception as e:  # 连不上就回退内存，但要大声说出来
            log.error("REDIS_URL 已配置但连接失败，幂等缓存回退进程内存（重启会丢）: %s", e)
    else:
        log.info("未配置 REDIS_URL，幂等缓存使用进程内存（重启会丢，仅限单副本开发）")
    return _MemoryBackend()


class IdempotencyStore:
    def __init__(self, backend=None) -> None:
        self._b = backend or _make_backend()

    @property
    def backend(self) -> str:
        return self._b.name

    @staticmethod
    def _k(tool: str, key: str) -> str:
        return f"{tool}:{key}"

    def begin(self, tool: str, key: str) -> tuple[str, dict[str, Any] | None]:
        try:
            return self._b.begin(self._k(tool, key))
        except Exception as e:
            # 缓存故障不能变成"重复执行"：拒绝本次，让调用方稍后重试
            log.error("幂等缓存读取失败 tool=%s: %s", tool, e)
            return "error", None

    def save(self, tool: str, key: str, result: dict[str, Any]) -> None:
        try:
            self._b.save(self._k(tool, key), result)
        except Exception as e:
            log.error("幂等结果写入失败 tool=%s: %s", tool, e)

    def release(self, tool: str, key: str) -> None:
        try:
            self._b.release(self._k(tool, key))
        except Exception as e:
            log.error("幂等执行权释放失败 tool=%s: %s", tool, e)
