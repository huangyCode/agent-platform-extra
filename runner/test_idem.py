"""幂等缓存：内存与 Redis 两种后端行为一致（Redis 用例在没配 TEST_REDIS_URL 时跳过）。"""
import os
import unittest

from idem import IdempotencyStore, _MemoryBackend


class _Cases:
    def store(self) -> IdempotencyStore:  # pragma: no cover
        raise NotImplementedError

    def test_first_acquires_then_hit(self):
        s = self.store()
        self.assertEqual(s.begin("t", "k1")[0], "acquired")
        self.assertEqual(s.begin("t", "k1")[0], "busy")  # 执行中的重复请求
        s.save("t", "k1", {"ok": True, "result": 1})
        state, cached = s.begin("t", "k1")
        self.assertEqual(state, "hit")
        self.assertEqual(cached, {"ok": True, "result": 1})

    def test_release_allows_retry(self):
        s = self.store()
        self.assertEqual(s.begin("t", "k2")[0], "acquired")
        s.release("t", "k2")
        self.assertEqual(s.begin("t", "k2")[0], "acquired")

    def test_keys_scoped_by_tool(self):
        s = self.store()
        s.begin("a", "k3")
        s.save("a", "k3", {"ok": True})
        self.assertEqual(s.begin("b", "k3")[0], "acquired")


class MemoryTest(_Cases, unittest.TestCase):
    def store(self):
        return IdempotencyStore(_MemoryBackend())


@unittest.skipUnless(os.environ.get("TEST_REDIS_URL"), "TEST_REDIS_URL 未配置")
class RedisTest(_Cases, unittest.TestCase):
    def store(self):
        from idem import _RedisBackend
        import uuid
        os.environ.setdefault("IDEM_KEY_PREFIX", "ap:idem:test:")
        b = _RedisBackend(os.environ["TEST_REDIS_URL"])
        st = IdempotencyStore(b)
        # 每个用例换前缀隔离
        suffix = uuid.uuid4().hex[:8]
        orig = st._k
        st._k = lambda tool, key: orig(tool, key) + ":" + suffix
        return st


if __name__ == "__main__":
    unittest.main()
