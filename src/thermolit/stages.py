"""stages.py — Pure-stdlib stage implementations for the 2-Pass survey pipeline."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List

from thermolit.config import (
    LLM_MAX_CONCURRENCY,
    LLM_REQUEST_RETRIES,
    MAX_EXCERPT_CHARS,
    NUM_FOLLOWUP_QUERIES,
    SEARCH_TOP_K,
)
from thermolit.hypothesis import normalize_experiment_plan, normalize_hypotheses
from thermolit.json_utils import extract_json, with_retries
from thermolit.llm_client import SimpleMessage
from thermolit.profiles.base import DomainProfile
from thermolit.providers import SearchProvider, dedup_papers
from thermolit.schemas import check_evidence, validate_extraction

logger = logging.getLogger("thermolit")


def build_evidence_table_md(papers: List[Dict[str, Any]]) -> str:
    header = "| # | Title | DOI | 年份 | 期刊 | Pass | 来源查询 |\n|---|---|---|---|---|---|---|"
    rows = [
        f"| {i} | {p['title'][:55]} | {p.get('doi', 'N/A')} | {p.get('year', '') or '—'} "
        f"| {str(p.get('venue', ''))[:28] or '—'} | {p.get('source_pass', '?')} "
        f"| {str(p.get('query_source', ''))[:40]} |"
        for i, p in enumerate(papers, 1)
    ]
    return "\n".join([header] + rows) if rows else header + "\n|(无)|"


def extract_one(llm: Any, paper: Dict[str, Any], profile: DomainProfile) -> Dict[str, Any]:
    prompt = profile.build_extraction_prompt(paper["text"], MAX_EXCERPT_CHARS)
    res = with_retries(
        lambda: llm.invoke([SimpleMessage(content=prompt)]),
        attempts=LLM_REQUEST_RETRIES,
        description=f"extract '{paper['title'][:40]}'",
    )
    normalized, err = validate_extraction(extract_json(res.content))
    if err:
        feedback = (
            f"{prompt}\n\nYour previous output was invalid: {err}\n"
            "Return ONLY the corrected valid JSON object now."
        )
        res2 = with_retries(
            lambda: llm.invoke([SimpleMessage(content=feedback)]),
            attempts=2,
            description=f"re-extract '{paper['title'][:40]}'",
        )
        normalized, err = validate_extraction(extract_json(res2.content))
        if err:
            raise ValueError(f"extraction schema validation failed after retry: {err}")
    assert normalized is not None
    normalized["evidence_check"] = check_evidence(normalized, paper["text"])
    normalized.update(
        title=paper.get("title", ""),
        doi=paper.get("doi", "N/A"),
        query_source=paper.get("query_source", ""),
        source_pass=paper.get("source_pass", 1),
    )
    return normalized


def _batch_extract(papers: List[Dict[str, Any]], pass_num: int,
                   profile: DomainProfile, make_llm: Callable[[], Any]) -> tuple[List[dict], List[dict]]:
    if not papers:
        return [], []
    llm = make_llm()

    def _job(p: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return extract_one(llm, {**p, "source_pass": p.get("source_pass", pass_num)}, profile)
        except Exception as exc:
            return {"error": str(exc)}

    with ThreadPoolExecutor(max_workers=LLM_MAX_CONCURRENCY) as pool:
        results = list(pool.map(_job, papers))
    records, errors = [], []
    for p, r in zip(papers, results):
        if r.get("error"):
            errors.append({"title": p.get("title", ""), "doi": p.get("doi", "N/A"),
                           "pass": pass_num, "error": r["error"]})
        else:
            records.append(r)
    return records, errors


def _vote_material(state: Dict[str, Any], records: List[dict]) -> str:
    cands = [str(r["material_system"]).strip() for r in records if r.get("material_system")]
    return Counter(cands).most_common(1)[0][0] if cands else (
        state.get("material_system") or state["initial_query"])


def _merge_metrics(st: Dict[str, Any], **kw: Any) -> dict:
    m = dict(st.get("metrics", {}))
    m.update(kw)
    return m


def make_stages(
    profile: DomainProfile,
    make_llm: Callable[[], Any],
    resolve_adapter: Callable[[Dict[str, Any]], SearchProvider],
) -> List[tuple[str, Callable[[Dict[str, Any]], dict]]]:
    """Build the ordered 10-stage survey pipeline for a given DomainProfile."""

    def pass1_search(st: Dict[str, Any]) -> dict:
        t0, q, k = time.time(), st["initial_query"], st.get("search_top_k") or SEARCH_TOP_K
        papers = resolve_adapter(st).search_sync(q, top_k=k)
        for p in papers:
            p["source_pass"] = 1
        return {"pass1_papers": papers, "material_system": st.get("material_system") or q,
                "metrics": _merge_metrics(st, pass1_search_time=time.time() - t0,
                                          pass1_papers_count=len(papers))}

    def pass1_extract(st: Dict[str, Any]) -> dict:
        t0 = time.time()
        recs, errs = _batch_extract(st.get("pass1_papers", []), 1, profile, make_llm)
        return {"pass1_records": recs, "error_records": errs,
                "material_system": _vote_material(st, recs),
                "metrics": _merge_metrics(st, pass1_extract_time=time.time() - t0,
                                          pass1_records_count=len(recs))}

    def pass1_audit(st: Dict[str, Any]) -> dict:
        t0 = time.time()
        audits = profile.audit_records(st.get("pass1_records", []))
        return {"pass1_audit": audits,
                "metrics": _merge_metrics(st, pass1_audit_time=time.time() - t0,
                                          pass1_gaps=profile.aggregate_missing(audits))}

    def query_refine(st: Dict[str, Any]) -> dict:
        t0, n = time.time(), st.get("num_followup", NUM_FOLLOWUP_QUERIES)
        if n == 0:
            return {"followup_queries": [], "metrics": _merge_metrics(st, refine_time=time.time() - t0)}
        audits, mat = st.get("pass1_audit", []), st.get("material_system") or st["initial_query"]
        gaps = profile.aggregate_missing(audits)
        gap_lines = [f"- {p} missing in {c} record(s) (hint: {profile.gap_query_hints.get(p, p)})"
                     for p, c in gaps.items()] or ["- no numeric domain parameter parsed yet"]
        flags = [f"{a['title'][:50]}: {'; '.join(a['flags'])}" for a in audits if a.get("flags")]
        prompt = (
            f"You are refining a literature search for the material system: {mat}\n"
            f"(domain profile: {profile.name} — {profile.description})\n\n"
            "Physics audit of Pass 1 found these evidence gaps:\n" + "\n".join(gap_lines)
            + "\n\nPhysics consistency flags:\n" + ("\n".join(flags) or "(none)")
            + f"\n\nGenerate exactly {n} targeted academic search queries in English. "
            f"Return ONLY a valid JSON array of {n} strings."
        )
        queries = None
        try:
            parsed = extract_json(make_llm().invoke([SimpleMessage(content=prompt)]).content)
            if isinstance(parsed, list) and parsed and all(isinstance(s, str) for s in parsed):
                queries = parsed[:n]
        except Exception as exc:
            logger.warning("查询生成失败,退化为模板查询: %s", exc)
        return {"followup_queries": queries or profile.fallback_queries(mat, list(gaps), n),
                "metrics": _merge_metrics(st, refine_time=time.time() - t0)}

    def pass2_search(st: Dict[str, Any]) -> dict:
        t0, k = time.time(), st.get("search_top_k") or SEARCH_TOP_K
        ad = resolve_adapter(st)

        async def _all() -> List[dict]:
            tasks = [ad.semantic_search_async(q, top_k=k) for q in st.get("followup_queries", [])]
            return [r for sub in await asyncio.gather(*tasks, return_exceptions=True)
                    if isinstance(sub, list) for r in sub]

        p2 = asyncio.run(_all())
        for p in p2:
            p["source_pass"] = 2
        merged = dedup_papers(st.get("pass1_papers", []) + p2)
        return {"pass2_papers": p2, "all_papers": merged,
                "metrics": _merge_metrics(st, pass2_search_time=time.time() - t0,
                                          pass2_papers_count=len(p2),
                                          deduped_total_papers=len(merged))}

    def pass2_extract(st: Dict[str, Any]) -> dict:
        t0 = time.time()
        seen = {(str(r.get("doi", "N/A")).lower(), str(r.get("title", "")).lower())
                for r in st.get("pass1_records", [])}
        fresh = [p for p in st.get("pass2_papers", [])
                 if (str(p.get("doi", "N/A")).lower(), str(p.get("title", "")).lower()) not in seen]
        recs, errs = _batch_extract(fresh, 2, profile, make_llm)
        merged = dedup_papers(st.get("pass1_records", []) + recs)
        skipped = (len(st.get("pass1_records", [])) + len(recs)) - len(merged)
        return {"pass2_records": recs, "all_records": merged,
                "error_records": st.get("error_records", []) + errs,
                "metrics": _merge_metrics(st, pass2_extract_time=time.time() - t0,
                                          duplicate_records_skipped=skipped)}

    def pass2_audit(st: Dict[str, Any]) -> dict:
        t0 = time.time()
        audits = profile.audit_records(st.get("all_records", []))
        return {"pass2_audit": audits, "audit_table_md": profile.build_table_md(audits),
                "metrics": _merge_metrics(st, pass2_audit_time=time.time() - t0,
                                          total_papers_analyzed=len(st.get("all_papers", [])),
                                          total_records_audited=len(audits))}

    def hypothesize(st: Dict[str, Any]) -> dict:
        t0 = time.time()
        if not profile.supports_research_loop:
            return {"hypotheses": [], "hypothesis_warnings": [f"profile '{profile.name}' 无假说钩子"],
                    "experiment_plan": {}, "experiment_warnings": [],
                    "metrics": dict(st.get("metrics", {}))}
        audits = st.get("pass2_audit", [])
        prompt = profile.build_hypothesis_prompt(
            st.get("material_system") or st["initial_query"],
            st.get("audit_table_md") or profile.build_table_md(audits),
            profile.aggregate_missing(audits),
        )
        hyps, warns = [], []
        try:
            res = with_retries(lambda: make_llm().invoke([SimpleMessage(content=prompt)]),
                               attempts=LLM_REQUEST_RETRIES, description="generate hypotheses")
            known = {str(a.get("doi")) for a in audits if a.get("doi")}
            hyps, warns = normalize_hypotheses(extract_json(res.content), known)
        except Exception as exc:
            warns.append(f"假说生成失败: {exc}")
        return {"hypotheses": hyps, "hypothesis_warnings": warns,
                "metrics": _merge_metrics(st, hypothesize_time=time.time() - t0,
                                          hypotheses_count=len(hyps))}

    def design_experiments(st: Dict[str, Any]) -> dict:
        t0, hyps = time.time(), st.get("hypotheses", [])
        if not profile.supports_research_loop or not hyps:
            return {"experiment_plan": {}, "experiment_warnings": ["无可用假说或 profile 不支持"],
                    "metrics": dict(st.get("metrics", {}))}
        plan, warns = {}, []
        try:
            prompt = profile.build_experiment_prompt(
                st.get("material_system") or st["initial_query"], hyps)
            res = with_retries(lambda: make_llm().invoke([SimpleMessage(content=prompt)]),
                               attempts=LLM_REQUEST_RETRIES, description="design experiments")
            plan, warns = normalize_experiment_plan(extract_json(res.content), hyps)
        except Exception as exc:
            warns.append(f"实验方案生成失败: {exc}")
        return {"experiment_plan": plan, "experiment_warnings": warns,
                "metrics": _merge_metrics(st, design_time=time.time() - t0,
                                          planned_measurements=len(plan.get("measurements", [])))}

    def synthesize(st: Dict[str, Any]) -> dict:
        t0, mat = time.time(), st.get("material_system") or st["initial_query"]
        audits = st.get("pass2_audit", [])
        table = st.get("audit_table_md") or profile.build_table_md(audits)
        prompt = profile.build_synthesis_prompt(
            mat, table, build_evidence_table_md(st.get("all_papers", [])),
            profile.aggregate_missing(audits),
            hypotheses=st.get("hypotheses") or None,
            experiment_plan=st.get("experiment_plan") or None,
        )
        body = with_retries(lambda: make_llm().invoke([SimpleMessage(content=prompt)]),
                            attempts=LLM_REQUEST_RETRIES, description="synthesize report").content
        note = "假说与实验方案为结构化对象,可用 `thermolit --verify` 程序化回验。\n" if st.get("hypotheses") else ""
        head = (f"# {mat} 领域调研报告({profile.name} profile)\n\n"
                f"> 数值以《Physics Audit Table》为准(程序计算,非 LLM 生成)。{note}\n")
        return {"deep_gap_report": head + body,
                "metrics": _merge_metrics(st, synthesis_time=time.time() - t0)}

    return [
        ("pass1_search", pass1_search), ("pass1_extract", pass1_extract),
        ("pass1_audit", pass1_audit), ("query_refine", query_refine),
        ("pass2_search", pass2_search), ("pass2_extract", pass2_extract),
        ("pass2_audit", pass2_audit), ("hypothesize", hypothesize),
        ("design_experiments", design_experiments), ("synthesize", synthesize),
    ]
