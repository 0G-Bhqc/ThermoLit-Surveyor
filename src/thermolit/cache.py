"""cache.py — SQLite result cache for LLM calls and literature search responses."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, Optional


class ResultCache:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        parent = Path(path).parent
        if str(parent) not in ("", "."):
            parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def __enter__(self) -> ResultCache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def make_key(kind: str, payload: Any) -> str:
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return f"{kind}:{hashlib.sha1(blob.encode('utf-8')).hexdigest()}"

    def get(self, kind: str, payload: Any) -> Optional[Any]:
        key = self.make_key(kind, payload)
        with self._lock:
            row = self.conn.execute("SELECT v FROM cache WHERE k=?", (key,)).fetchone()
            if row is None:
                return None
            try:
                return json.loads(row[0])
            except (TypeError, json.JSONDecodeError):
                # Drop damaged cache entries so callers recompute cleanly.
                self.conn.execute("DELETE FROM cache WHERE k=?", (key,))
                self.conn.commit()
                return None

    def set(self, kind: str, payload: Any, value: Any) -> None:
        blob = json.dumps(value, ensure_ascii=False)
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO cache (k, v) VALUES (?, ?)",
                (self.make_key(kind, payload), blob))
            self.conn.commit()

    def clear(self) -> int:
        with self._lock:
            n = self.conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
            self.conn.execute("DELETE FROM cache")
            self.conn.commit()
        return n


_global_cache: Optional[ResultCache] = None
_global_cache_path: Optional[str] = None
_global_cache_lock = threading.Lock()


def get_global_cache() -> Optional[ResultCache]:
    """Lazily create/reuse the global SQLite cache keyed by THERMOLIT_CACHE."""
    global _global_cache, _global_cache_path
    from thermolit.config import THERMOLIT_CACHE

    if not THERMOLIT_CACHE:
        return None
    with _global_cache_lock:
        if _global_cache is None or _global_cache_path != THERMOLIT_CACHE:
            if _global_cache is not None:
                _global_cache.close()
            _global_cache = ResultCache(THERMOLIT_CACHE)
            _global_cache_path = THERMOLIT_CACHE
        return _global_cache


class _CachedLLM:
    """Invoke proxy that caches text responses by normalized payload."""

    def __init__(self, inner: Any, cache: ResultCache, model: str,
                 stats: Optional[Dict[str, int]] = None, *, identity: Optional[dict] = None):
        self._inner = inner
        self._cache = cache
        self._model = model
        self._identity = identity if identity is not None else {"instance": uuid.uuid4().hex}
        self._stats_lock = getattr(stats, "lock", threading.Lock())
        self._stats = stats if stats is not None else {"llm_cache_hits": 0,
                                                       "llm_cache_misses": 0}

    def invoke(self, messages, **kwargs):
        def serialize(message):
            if hasattr(message, "model_dump"):
                return message.model_dump(mode="json")
            return {"type": getattr(message, "type", type(message).__name__),
                    "content": message.content}

        payload = {"version": 2, "model": self._model, "identity": self._identity,
                   "messages": [serialize(message) for message in messages], "kwargs": kwargs}
        hit = self._cache.get("llm", payload)
        if hit is not None:
            with self._stats_lock:
                self._stats["llm_cache_hits"] += 1

            class _Cached:
                content = hit

            return _Cached()
        with self._stats_lock:
            self._stats["llm_cache_misses"] += 1
        res = self._inner.invoke(messages, **kwargs)
        self._cache.set("llm", payload, res.content)
        return res
