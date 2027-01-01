"""graph.py — Pure-stdlib 2-Pass physics-constrained survey pipeline with optional SQLite resume."""
from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import time
from typing import Any, Callable, Dict, List, TypedDict
from urllib.parse import urlsplit

from thermolit import doi as doi_mod
from thermolit.cache import _CachedLLM, get_global_cache
from thermolit.config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    LLM_TEMPERATURE,
    NUM_FOLLOWUP_QUERIES,
    SEARCH_TOP_K,
)
from thermolit.llm_client import (
    OpenAICompatibleClient,
    UsageTracker,
    _active_tracker,
    _cache_stats,
    _RunStats,
    _TrackingLLM,
)
from thermolit.profiles.base import DomainProfile
from thermolit.profiles.thermoelectric import THERMOELECTRIC_PROFILE
from thermolit.providers import SearchProvider, get_search_provider
from thermolit.stages import build_evidence_table_md, extract_one, make_stages

_extract_one = extract_one

__all__ = ["AgentState", "SurveyPipeline", "UsageTracker", "_TrackingLLM", "_extract_one",
           "_make_llm", "build_evidence_table_md", "build_survey_app", "get_adapter", "run_agent"]


class AgentState(TypedDict, total=False):
    initial_query: str
    material_system: str
    search_top_k: int
    num_followup: int
    provider: str
    pass1_papers: List[dict]
    pass1_records: List[dict]
    pass1_audit: List[dict]
    followup_queries: List[str]
    pass2_papers: List[dict]
    pass2_records: List[dict]
    pass2_audit: List[dict]
    all_papers: List[dict]
    all_records: List[dict]
    error_records: List[dict]
    audit_table_md: str
    knowledge_graph: dict
    hypotheses: List[dict]
    hypothesis_warnings: List[str]
    experiment_plan: dict
    experiment_warnings: List[str]
    doi_check: dict
    doi_warnings: List[str]
    deep_gap_report: str
    metrics: dict


_adapter: SearchProvider | None = None
_apps: Dict[tuple, SurveyPipeline] = {}


def get_adapter(provider: str | None = None) -> SearchProvider:
    global _adapter
    if provider is not None:
        return get_search_provider(provider)
    if _adapter is None:
        _adapter = get_search_provider()
    return _adapter


def _make_llm() -> Any:
    base = OpenAICompatibleClient(
        api_key=LLM_API_KEY, base_url=LLM_BASE_URL, model=LLM_MODEL, temperature=LLM_TEMPERATURE)
    llm: Any = base
    tracker = _active_tracker.get()
    if tracker is not None:
        llm = _TrackingLLM(base, tracker)
    cache = get_global_cache()
    if cache is not None:
        ep = urlsplit(LLM_BASE_URL)
        safe_ep = (ep.scheme, ep.hostname, ep.port, ep.path)
        llm = _CachedLLM(llm, cache, LLM_MODEL, _cache_stats.get(), identity={
            "provider": "OpenAICompatibleClient", "endpoint": safe_ep, "temperature": LLM_TEMPERATURE})
    return llm


class SurveyPipeline:
    """Sequential stage runner with optional stdlib sqlite3 stage checkpointing."""

    def __init__(self, stages: List[tuple[str, Callable[[Dict[str, Any]], dict]]], checkpoint_path: str | None = None) -> None:
        self.stages, self.checkpoint_path = stages, checkpoint_path

    def _connect(self) -> sqlite3.Connection:
        assert self.checkpoint_path is not None
        conn = sqlite3.connect(self.checkpoint_path)
        conn.execute("CREATE TABLE IF NOT EXISTS checkpoints ("
                     "thread_id TEXT NOT NULL, stage TEXT NOT NULL, "
                     "state_json TEXT NOT NULL, PRIMARY KEY (thread_id, stage))")
        return conn

    def _load(self, thread_id: str) -> Dict[str, dict]:
        if not self.checkpoint_path:
            return {}
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute("SELECT stage, state_json FROM checkpoints WHERE thread_id=?", (thread_id,)).fetchall()
        return {stage: json.loads(blob) for stage, blob in rows}

    def _save(self, thread_id: str, stage: str, state: dict) -> None:
        if not self.checkpoint_path:
            return
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute("INSERT OR REPLACE INTO checkpoints (thread_id, stage, state_json) "
                             "VALUES (?, ?, ?)", (thread_id, stage, json.dumps(state, ensure_ascii=False)))

    def invoke(self, state: AgentState, config: dict | None = None) -> dict:
        tid = ((config or {}).get("configurable") or {}).get("thread_id", "default")
        saved, current = self._load(tid), dict(state)
        for name, fn in self.stages:
            current = dict(saved[name]) if name in saved else {**current, **fn(current)}
            if name not in saved:
                self._save(tid, name, current)
        return current


def build_survey_app(profile: DomainProfile | None = None,
                     checkpoint_path: str | None = None) -> SurveyPipeline:
    """Build and cache the 10-stage survey pipeline for a DomainProfile."""
    profile = profile or THERMOELECTRIC_PROFILE
    cache_key = (profile.name, checkpoint_path)
    if cache_key not in _apps:
        def resolve_adapter(st: Dict[str, Any]) -> SearchProvider:
            return get_adapter(st["provider"]) if st.get("provider") is not None else get_adapter()

        _apps[cache_key] = SurveyPipeline(
            make_stages(profile, lambda: _make_llm(), resolve_adapter), checkpoint_path=checkpoint_path)
    return _apps[cache_key]


def run_agent(query: str = "Bi2Te3 thermoelectric figure of merit zT Seebeck conductivity",
              profile: DomainProfile | None = None, top_k: int | None = None,
              num_followup: int | None = None, check_dois: bool = True,
              checkpoint_path: str | None = None, provider: str | None = None) -> dict:
    """Run the 2-Pass physics-constrained survey pipeline end to end."""
    profile = profile or THERMOELECTRIC_PROFILE
    resolved_top_k = SEARCH_TOP_K if top_k is None else top_k
    resolved_followup = NUM_FOLLOWUP_QUERIES if num_followup is None else num_followup
    for name, val, lo, hi in (("top_k", resolved_top_k, 1, 20),
                              ("num_followup", resolved_followup, 0, 8)):
        if isinstance(val, bool) or not isinstance(val, int) or not lo <= val <= hi:
            raise ValueError(f"{name} 必须在 [{lo}, {hi}] 且为整数")
    stats, tracker = _RunStats(), UsageTracker()
    state: AgentState = {"initial_query": query, "material_system": query,
                         "search_top_k": resolved_top_k, "num_followup": resolved_followup, "metrics": {}}
    if provider is not None:
        state["provider"] = provider
    app = build_survey_app(profile, checkpoint_path=checkpoint_path)
    t_tok, s_tok, t0 = _active_tracker.set(tracker), _cache_stats.set(stats), time.time()
    try:
        if checkpoint_path:
            tid = hashlib.sha1(f"{profile.name}|{query}".encode()).hexdigest()[:16]
            final = app.invoke(state, config={"configurable": {"thread_id": tid}})
        else:
            final = app.invoke(state)
    finally:
        _active_tracker.reset(t_tok)
        _cache_stats.reset(s_tok)
    final["metrics"].update(total_pipeline_duration=time.time() - t0, profile=profile.name,
                            llm_usage=tracker.as_dict(), llm_cache=dict(stats))
    t_doi, dois = time.time(), doi_mod.extract_dois(final.get("all_records", []), final.get("hypotheses", []))
    if check_dois and dois:
        s = doi_mod.summarize(doi_mod.check_dois(dois))
        final["doi_check"] = s
        final["doi_warnings"] = [f"DOI 在注册库中不存在: {d}" for d in s["missing"]] + [
            f"DOI 无法核验(网络/限流): {d}" for d in s["unknown"]]
    else:
        final["doi_check"], final["doi_warnings"] = {"ok": [], "missing": [], "unknown": [], "skipped": True}, []
    final["metrics"]["doi_check_time"] = time.time() - t_doi
    return final
