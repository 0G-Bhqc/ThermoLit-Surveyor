"""adapter.py — Optional Sciverse search plugin (`pip install 'thermolit-surveyor[sciverse]'`)."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional

from thermolit.config import SCIVERSE_TOKEN, is_configured
from thermolit.providers import (
    dedup_papers,
    numeric_density_score,
    resolve_doi_by_title,
    sanitize_title,
)

try:
    from sciverse import AgentToolsClient
except ImportError:  # pragma: no cover
    AgentToolsClient = None  # type: ignore[assignment]

logger = logging.getLogger("thermolit")

__all__ = [
    "SciverseAdapter",
    "SciverseNotConfiguredError",
    "dedup_papers",
    "numeric_density_score",
    "resolve_doi_by_title",
    "sanitize_title",
]


class SciverseNotConfiguredError(RuntimeError):
    pass


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class SciverseAdapter:
    """Optional Sciverse API adapter implementing SearchProvider."""

    def __init__(self, token: str = SCIVERSE_TOKEN, *, cache_namespace: Optional[str] = None,
                 cache_ttl_seconds: float = 86400):
        self.token = token
        self._client: Optional[Any] = None
        if cache_namespace is not None and (
                not isinstance(cache_namespace, str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", cache_namespace)
                or cache_namespace == token):
            raise ValueError("cache_namespace 必须是不包含凭证的短名称")
        if not math.isfinite(cache_ttl_seconds) or cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds 必须为有限非负数")
        self._search_cache_namespace = cache_namespace or uuid.uuid4().hex
        self._search_cache_account = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self._search_cache_ttl = float(cache_ttl_seconds)

    @property
    def client(self) -> Any:
        if self._client is None:
            if AgentToolsClient is None:
                raise SciverseNotConfiguredError(
                    "sciverse 包未安装:请先 `pip install 'thermolit-surveyor[sciverse]'`")
            if not is_configured(self.token):
                raise SciverseNotConfiguredError(
                    "SCIVERSE_TOKEN 未配置:请在 .env 或环境变量中设置")
            self._client = AgentToolsClient(token=self.token)
        return self._client

    async def semantic_search_async(self, query: str, top_k: int = 3, *,
                                    refresh: bool = False) -> List[Dict[str, Any]]:
        from thermolit.cache import get_global_cache

        cache = get_global_cache()
        cache_payload = {
            "version": 3, "provider": "sciverse", "namespace": self._search_cache_namespace,
            "account": self._search_cache_account, "query": query, "top_k": top_k,
        }
        if cache is not None and not refresh:
            try:
                cached = cache.get("search", cache_payload)
            except (sqlite3.Error, ValueError, TypeError) as exc:
                logger.warning("检索缓存读取失败，直接请求后端: %s", type(exc).__name__)
                cached = None
            if isinstance(cached, dict):
                fetched = cached.get("fetched_at")
                papers = cached.get("papers")
                if (isinstance(fetched, (int, float)) and not isinstance(fetched, bool)
                        and 0 <= time.time() - fetched < self._search_cache_ttl
                        and isinstance(papers, list)):
                    return papers

        fetch_k = max(top_k * 2, top_k + 2)
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                result = self.client.semantic_search(query=query, top_k=fetch_k)
                if asyncio.iscoroutine(result):
                    result = await result
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(2.0 * (2 ** attempt))
        if last_exc is not None:
            raise last_exc

        hits = _get(result, "hits", None)
        if hits is None and isinstance(result, dict):
            hits = result.get("hits", [])

        candidates: List[Dict[str, Any]] = []
        for hit in hits or []:
            chunk = str(_get(hit, "chunk", "") or "")
            abstract = str(_get(hit, "abstract", "") or "")
            text = f"Chunk: {chunk}\nAbstract: {abstract}".strip()
            if not text:
                continue
            candidates.append({
                "title": sanitize_title(str(_get(hit, "title", "Sciverse Hit")
                                            or "Sciverse Hit")),
                "text": text,
                "doi": str(_get(hit, "doi", "N/A") or "N/A"),
                "venue": str(_get(hit, "publication_venue_name_unified", "") or ""),
                "year": _get(hit, "publication_published_year", ""),
                "query_source": query,
                "_relevance": float(_get(hit, "score", 0) or 0),
                "_density": numeric_density_score(text),
            })
        candidates.sort(key=lambda c: (c["_density"], c["_relevance"]), reverse=True)

        papers: List[Dict[str, Any]] = []
        for c in candidates[:top_k]:
            doi = c["doi"]
            if doi in ("N/A", "", "none", "None"):
                doi = resolve_doi_by_title(c["title"]) or "N/A"
            c.pop("_relevance", None)
            c.pop("_density", None)
            c["doi"] = doi
            papers.append(c)

        if cache is not None:
            try:
                cache.set("search", cache_payload, {"fetched_at": time.time(), "papers": papers})
            except (sqlite3.Error, ValueError, TypeError) as exc:
                logger.warning("检索缓存写入失败: %s", type(exc).__name__)
        return papers

    def search_sync(self, query: str, top_k: int = 3, *,
                    refresh: bool = False) -> List[Dict[str, Any]]:
        return asyncio.run(self.semantic_search_async(query, top_k=top_k, refresh=refresh))
