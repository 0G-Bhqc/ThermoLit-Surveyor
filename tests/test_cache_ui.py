"""结果缓存与 Gradio 界面格式化的离线测试。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from thermolit.cache import ResultCache, _CachedLLM, get_global_cache
from thermolit.ui import format_state


class TestResultCache(unittest.TestCase):
    def test_roundtrip_and_miss(self):
        c = ResultCache("eval/results/test_cache.db")
        self.assertIsNone(c.get("llm", {"p": 1}))
        c.set("llm", {"p": 1}, {"content": "hello"})
        self.assertEqual(c.get("llm", {"p": 1}), {"content": "hello"})
        self.assertEqual(c.clear(), 1)
        self.assertIsNone(c.get("llm", {"p": 1}))

    def test_key_is_payload_normalized(self):
        # json.dumps(sort_keys=True):键序不影响命中
        self.assertEqual(ResultCache.make_key("llm", {"a": 1, "b": 2}),
                         ResultCache.make_key("llm", {"b": 2, "a": 1}))

    def test_corrupt_entry_is_removed_and_treated_as_miss(self):
        with TemporaryDirectory() as directory:
            c = ResultCache(str(Path(directory) / "cache.db"))
            key = ResultCache.make_key("llm", {"p": 2})
            c.conn.execute("INSERT INTO cache (k, v) VALUES (?, ?)", (key, "{"))
            c.conn.commit()

            self.assertIsNone(c.get("llm", {"p": 2}))
            self.assertIsNone(c.get("llm", {"p": 2}))
            self.assertIsNone(c.conn.execute(
                "SELECT v FROM cache WHERE k=?", (key,)).fetchone())


class _Msg:
    def __init__(self, content):
        self.content = content


class _Inner:
    def __init__(self):
        self.calls = 0

    def invoke(self, messages, **kwargs):
        self.calls += 1
        return _Msg(f"resp-{self.calls}")


class TestCachedLLM(unittest.TestCase):
    def test_miss_then_hit(self):
        cache = ResultCache("eval/results/test_cachedllm.db")
        cache.clear()
        inner = _Inner()
        stats = {"llm_cache_hits": 0, "llm_cache_misses": 0}
        llm = _CachedLLM(inner, cache, "test-model", stats)

        first = llm.invoke([_Msg("same prompt")])
        second = llm.invoke([_Msg("same prompt")])
        self.assertEqual(inner.calls, 1)          # 第二次命中缓存,不再调用
        self.assertEqual(first.content, second.content)
        self.assertEqual(stats, {"llm_cache_hits": 1, "llm_cache_misses": 1})

    def test_different_prompt_misses(self):
        cache = ResultCache("eval/results/test_cachedllm.db")
        cache.clear()
        inner = _Inner()
        llm = _CachedLLM(inner, cache, "test-model")
        llm.invoke([_Msg("prompt A")])
        llm.invoke([_Msg("prompt B")])
        self.assertEqual(inner.calls, 2)


class TestGlobalCache(unittest.TestCase):
    def setUp(self):
        import thermolit.cache as cm

        cm._global_cache = None
        cm._global_cache_path = None

    def test_enabled_by_env(self):
        with patch("thermolit.config.THERMOLIT_CACHE",
                   "eval/results/test_global_cache.db"):
            c1 = get_global_cache()
            c2 = get_global_cache()
            self.assertIs(c1, c2)                 # 同路径单例
            self.assertIsInstance(c1, ResultCache)

    def test_disabled_without_env(self):
        with patch("thermolit.config.THERMOLIT_CACHE", ""):
            self.assertIsNone(get_global_cache())


class TestAdapterSearchCache(unittest.TestCase):
    def test_second_search_hits_cache(self):
        from thermolit.adapter import SciverseAdapter

        ad = SciverseAdapter(token="dummy")
        ad._client = MagicMock()
        ad._client.semantic_search.return_value = {
            "hits": [{"title": "T", "chunk": "c", "doi": "10.1000/x",
                      "abstract": "a"}]}
        cache = ResultCache("eval/results/test_adapter_cache.db")
        cache.clear()
        with patch("thermolit.config.THERMOLIT_CACHE",
                   "eval/results/test_adapter_cache.db"), \
             patch("thermolit.cache._global_cache", cache), \
             patch("thermolit.cache._global_cache_path", None):
            first = ad.search_sync("Bi2Te3 zT", top_k=2)
            second = ad.search_sync("Bi2Te3 zT", top_k=2)
        self.assertEqual(ad._client.semantic_search.call_count, 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(first[0]["doi"], "10.1000/x")


class TestFormatState(unittest.TestCase):
    def test_formats_four_panels(self):
        meta, report, audit, hyp = format_state({
            "material_system": "Bi2Te3",
            "deep_gap_report": "# 报告",
            "audit_table_md": "| 表 |",
            "hypotheses": [{"id": "H1"}],
            "metrics": {"total_records_audited": 5,
                        "llm_usage": {"total_tokens": 42},
                        "llm_cache": {"llm_cache_hits": 3}},
        })
        self.assertIn("Bi2Te3", meta)
        self.assertIn("42", meta)
        self.assertEqual(report, "# 报告")
        self.assertEqual(audit, "| 表 |")
        self.assertIn("H1", hyp)

    def test_empty_state_tolerated(self):
        meta, report, audit, hyp = format_state({})
        self.assertIn("?", meta)
        self.assertIn("无报告", report)
        self.assertIn("无假说", hyp)


if __name__ == "__main__":
    unittest.main()

class TestCacheIdentity(unittest.TestCase):
    def test_backend_and_complete_messages_are_isolated(self):
        cache = ResultCache(":memory:")
        a, b = _Inner(), _Inner()
        one = _CachedLLM(a, cache, "model", identity={"endpoint": "A"})
        two = _CachedLLM(b, cache, "model", identity={"endpoint": "B"})
        one.invoke([_Msg("first"), _Msg("second")])
        two.invoke([_Msg("first"), _Msg("second")])
        one.invoke([_Msg("first"), _Msg("changed")])
        one.invoke([_Msg("first"), _Msg("second")])
        self.assertEqual(a.calls, 2)
        self.assertEqual(b.calls, 1)
        cache.conn.close()


class TestSearchProviderIsolation(unittest.TestCase):
    def test_different_instances_do_not_share_search_results(self):
        from thermolit.adapter import SciverseAdapter
        cache = ResultCache(":memory:")
        first, second = SciverseAdapter(token="a"), SciverseAdapter(token="b")
        first._client, second._client = MagicMock(), MagicMock()
        first._client.semantic_search.return_value = {"hits": [{"title": "A", "doi": "10.1/a", "chunk": "a"}]}
        second._client.semantic_search.return_value = {"hits": [{"title": "B", "doi": "10.1/b", "chunk": "b"}]}
        with patch("thermolit.cache.get_global_cache", return_value=cache):
            first.search_sync("same", 2)
            result = second.search_sync("same", 2)
        self.assertEqual(result[0]["title"], "B")
        self.assertEqual(second._client.semantic_search.call_count, 1)
        cache.conn.close()


class TestSearchCacheRefresh(unittest.TestCase):
    def test_explicit_scope_ttl_refresh_and_account_isolation(self):
        from thermolit.adapter import SciverseAdapter
        cache = ResultCache(":memory:")
        a = SciverseAdapter(token="token-a", cache_namespace="shared", cache_ttl_seconds=10)
        b = SciverseAdapter(token="token-a", cache_namespace="shared", cache_ttl_seconds=10)
        c = SciverseAdapter(token="token-b", cache_namespace="shared", cache_ttl_seconds=10)
        for adapter, title in ((a, "A"), (b, "B"), (c, "C")):
            adapter._client = MagicMock()
            adapter._client.semantic_search.return_value = {"hits": [{"title": title, "doi": "10.1/x", "chunk": "value"}]}
        with patch("thermolit.cache.get_global_cache", return_value=cache), \
             patch("thermolit.adapter.time.time", return_value=100.0):
            self.assertEqual(a.search_sync("same", 2)[0]["title"], "A")
            self.assertEqual(b.search_sync("same", 2)[0]["title"], "A")
            self.assertEqual(c.search_sync("same", 2)[0]["title"], "C")
            self.assertEqual(b.search_sync("same", 2, refresh=True)[0]["title"], "B")
        with patch("thermolit.cache.get_global_cache", return_value=cache), \
             patch("thermolit.adapter.time.time", return_value=111.0):
            self.assertEqual(a.search_sync("same", 2)[0]["title"], "A")
        self.assertEqual(a._client.semantic_search.call_count, 2)
        self.assertEqual(b._client.semantic_search.call_count, 1)
        self.assertEqual(c._client.semantic_search.call_count, 1)
        cache.conn.close()

    def test_unavailable_cache_falls_back_to_backend(self):
        from thermolit.adapter import SciverseAdapter
        cache = ResultCache(":memory:")
        cache.conn.close()
        adapter = SciverseAdapter(token="token")
        adapter._client = MagicMock()
        adapter._client.semantic_search.return_value = {"hits": [{"title": "A", "doi": "10.1/x", "chunk": "value"}]}
        with patch("thermolit.cache.get_global_cache", return_value=cache):
            self.assertEqual(adapter.search_sync("test", 2)[0]["title"], "A")
        self.assertEqual(adapter._client.semantic_search.call_count, 1)
