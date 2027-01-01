"""providers.py — Zero-dependency literature search providers (OpenAlex, Crossref) and helpers."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import math
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
import uuid
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

logger = logging.getLogger("thermolit")
_OPENALEX_API = "https://api.openalex.org/works"
_CROSSREF_API = "https://api.crossref.org/works"
_TITLE_SIM_THRESHOLD = 0.60
_DEFAULT_TIMEOUT = 15.0
_NUMERIC_DENSITY_RE = re.compile(
    r"(\d+\.?\d*\s*(?:[eE×x]\s*10)?\^?\s*[-+]?\d*\s*(?:µ|μ|u|m|k|c)?\s*"
    r"(?:V/K|V K-1|S/cm|S m-1|S/m|W/mK|W m-1 K-1|W/m K|mW/cm|W/cm|µΩ|μΩ|uΩ|mΩ|Ω\s*·?\s*cm"
    r"|ohm\s*·?\s*cm|cm-3|cm\^?-?3|cm2/Vs|cm\^?2\s*/\s*Vs))"
    r"|(?:zT|ZT|figure of merit|Seebeck coefficient|electrical conductivity|"
    r"thermal conductivity|carrier concentration)",
    re.I,
)


def numeric_density_score(text: str) -> int:
    """Count numeric-transport-unit and parameter keyword hits for ranking."""
    return len(_NUMERIC_DENSITY_RE.findall(text or ""))


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", str(title).lower()).strip()


def sanitize_title(title: str) -> str:
    """Unescape HTML entities and strip XML/HTML/JATS/MathML tags."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html.unescape(str(title)))).strip()


def dedup_papers(papers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate by normalized DOI, falling back to lowercased title."""
    seen_doi, seen_title, out = set(), set(), []
    for p in papers:
        doi = str(p.get("doi", "N/A")).strip().lower().removeprefix("https://doi.org/")
        title = str(p.get("title", "")).strip().lower()
        if doi not in ("n/a", "", "none"):
            if doi not in seen_doi:
                seen_doi.add(doi)
                out.append(p)
        elif not title or title not in seen_title:
            if title:
                seen_title.add(title)
            out.append(p)
    return out


def _http_get_json(url: str, params: Dict[str, Any], timeout: float = _DEFAULT_TIMEOUT) -> Any:
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}",
                                 headers={"Accept": "application/json", "User-Agent": "ThermoLit-Surveyor/0.7"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise RuntimeError(f"HTTP {status} for {url}")
        return json.loads(resp.read().decode("utf-8"))


def resolve_doi_by_title(title: str, timeout: float = _DEFAULT_TIMEOUT) -> Optional[str]:
    """Resolve a paper title to DOI via Crossref using similarity thresholding."""
    if not title or not title.strip():
        return None
    try:
        data = _http_get_json(_CROSSREF_API, {"query.title": title, "rows": 3,
                                              "select": "DOI,title", "mailto": "thermolit-surveyor"}, timeout)
        items = (data.get("message") or {}).get("items") or []
        norm_q, best_doi, best_sim = _norm_title(title), None, 0.0
        for item in items:
            doi = str(item.get("DOI", "") or "").strip()
            sim = SequenceMatcher(None, norm_q, _norm_title(" ".join(item.get("title") or []))).ratio()
            if doi and sim > best_sim:
                best_doi, best_sim = doi, sim
        return best_doi.lower() if best_doi and best_sim >= _TITLE_SIM_THRESHOLD else None
    except Exception:
        return None


def reconstruct_abstract(inverted_index: Any) -> str:
    """Reconstruct plain-text abstract from OpenAlex abstract_inverted_index."""
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    tokens = sorted((pos, str(word)) for word, positions in inverted_index.items()
                    if isinstance(positions, list) for pos in positions if isinstance(pos, int))
    return " ".join(word for _, word in tokens).strip()


def _cache_get(payload: dict, ttl: float) -> Optional[List[Dict[str, Any]]]:
    from thermolit.cache import get_global_cache
    cache = get_global_cache()
    if cache is None:
        return None
    try:
        cached = cache.get("search", payload)
    except (sqlite3.Error, ValueError, TypeError) as exc:
        logger.warning("检索缓存读取失败，直接请求后端: %s", type(exc).__name__)
        return None
    if isinstance(cached, dict):
        fetched, papers = cached.get("fetched_at"), cached.get("papers")
        if (isinstance(fetched, (int, float)) and not isinstance(fetched, bool)
                and 0 <= time.time() - fetched < ttl and isinstance(papers, list)):
            return papers
    return None


def _cache_set(payload: dict, papers: List[Dict[str, Any]]) -> None:
    from thermolit.cache import get_global_cache
    cache = get_global_cache()
    if cache is not None:
        try:
            cache.set("search", payload, {"fetched_at": time.time(), "papers": papers})
        except (sqlite3.Error, ValueError, TypeError) as exc:
            logger.warning("检索缓存写入失败: %s", type(exc).__name__)


@runtime_checkable
class SearchProvider(Protocol):
    def search_sync(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        ...

    async def semantic_search_async(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        ...


class _HttpSearchProvider:
    provider_name: str = ""

    def __init__(self, *, mailto: Optional[str] = None, timeout: float = _DEFAULT_TIMEOUT,
                 cache_namespace: Optional[str] = None, cache_ttl_seconds: float = 86400) -> None:
        from thermolit.config import THERMOLIT_MAILTO
        if not math.isfinite(cache_ttl_seconds) or cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds 必须为有限非负数")
        self.mailto, self.timeout = mailto or THERMOLIT_MAILTO, timeout
        self._namespace, self._ttl = cache_namespace or uuid.uuid4().hex, float(cache_ttl_seconds)

    def _fetch(self, query: str, fetch_k: int) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def search_sync(self, query: str, top_k: int = 3, *, refresh: bool = False) -> List[Dict[str, Any]]:
        payload = {"version": 3, "provider": self.provider_name,
                   "namespace": self._namespace, "query": query, "top_k": top_k}
        if not refresh and (cached := _cache_get(payload, self._ttl)) is not None:
            return cached
        candidates = self._fetch(query, max(top_k * 2, top_k + 2))
        candidates.sort(key=lambda c: (c["_density"], c["_relevance"]), reverse=True)
        papers = [{k: v for k, v in c.items() if k not in ("_density", "_relevance")}
                  for c in candidates[:top_k]]
        _cache_set(payload, papers)
        return papers

    async def semantic_search_async(self, query: str, top_k: int = 3, *,
                                    refresh: bool = False) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.search_sync, query, top_k, refresh=refresh)


class OpenAlexProvider(_HttpSearchProvider):
    """Default zero-key search provider backed by the public OpenAlex Works API."""

    provider_name = "openalex"

    def _fetch(self, query: str, fetch_k: int) -> List[Dict[str, Any]]:
        data = _http_get_json(_OPENALEX_API, {"search": query, "per-page": fetch_k, "mailto": self.mailto}, self.timeout)
        out = []
        for work in data.get("results") or []:
            title = sanitize_title(work.get("title") or "OpenAlex Work")
            abstract = reconstruct_abstract(work.get("abstract_inverted_index"))
            text = f"Title: {title}\nAbstract: {abstract}".strip() if abstract else title
            doi = str(work.get("doi") or "N/A").strip().lower().removeprefix("https://doi.org/")
            src = (work.get("primary_location") or {}).get("source") or {}
            out.append({"title": title, "text": text, "doi": doi or "N/A",
                        "venue": str(src.get("display_name") or ""), "year": work.get("publication_year") or "",
                        "query_source": query, "_relevance": float(work.get("relevance_score") or 0.0),
                        "_density": numeric_density_score(text)})
        return out


class CrossrefProvider(_HttpSearchProvider):
    """Zero-key search provider backed by the public Crossref Works API."""

    provider_name = "crossref"

    def _fetch(self, query: str, fetch_k: int) -> List[Dict[str, Any]]:
        data = _http_get_json(_CROSSREF_API, {"query": query, "rows": fetch_k, "mailto": self.mailto}, self.timeout)
        out = []
        for item in (data.get("message") or {}).get("items") or []:
            title = sanitize_title(" ".join(item.get("title") or []) or "Crossref Work")
            abstract = sanitize_title(item.get("abstract") or "")
            text = f"Title: {title}\nAbstract: {abstract}".strip() if abstract else title
            year: Any = next((((item.get(k) or {}).get("date-parts") or [[]])[0][0]
                              for k in ("published-print", "published-online", "issued", "created")
                              if ((item.get(k) or {}).get("date-parts") or [[]])[0]), "")
            out.append({"title": title, "text": text, "doi": str(item.get("DOI") or "N/A").strip().lower() or "N/A",
                        "venue": " ".join(item.get("container-title") or []), "year": year,
                        "query_source": query, "_relevance": float(item.get("score") or 0.0),
                        "_density": numeric_density_score(text)})
        return out


def get_search_provider(name: str | None = None) -> SearchProvider:
    """Resolve provider by explicit name, THERMOLIT_PROVIDER env var, or 'openalex'."""
    selected = (name or os.getenv("THERMOLIT_PROVIDER") or "openalex").strip().lower()
    if selected == "openalex":
        return OpenAlexProvider()
    if selected == "crossref":
        return CrossrefProvider()
    if selected == "sciverse":
        from thermolit.adapter import SciverseAdapter
        return SciverseAdapter()
    raise ValueError(f"Unknown search provider '{selected}'; expected openalex, crossref, or sciverse")
