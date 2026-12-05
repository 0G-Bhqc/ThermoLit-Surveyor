#!/usr/bin/env python
"""
evaluate.py — 金标评测脚本:对每条金标记录抽取一次,
与人工核对的 SI 真值比对,产出字段召回率 / 数值误差 / 编造率。

  python eval/evaluate.py --gold eval/golden/thermoelectric_sample.jsonl --validate
  python eval/evaluate.py --gold eval/golden/thermoelectric_sample.jsonl --mode demo
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

REQUIRED_KEYS = {"id", "profile", "excerpt", "expected"}
EXPECTED_VALUE_KEYS = {"seebeck_coefficient", "electrical_conductivity",
                       "thermal_conductivity", "zT_value"}
AUDIT_KEY = {"seebeck_coefficient": "S_si_V_per_K",
             "electrical_conductivity": "sigma_si_S_per_m",
             "thermal_conductivity": "kappa_si_W_per_mK",
             "zT_value": "zT_reported"}

_ORIGINAL_UNITS = {
    "seebeck_coefficient": re.compile(r"[µμum]?V\s*(?:/\s*K\b|[·\s]*K\s*\^?-1)"),
    "electrical_conductivity": re.compile(
        r"(?:S\s*(?:/\s*c?m\b|[·\s]*c?m\s*\^?-1)"
        r"|[µμum]?(?:Ω|ohm)\s*[·\s]*c?m\b)", re.IGNORECASE),
    "thermal_conductivity": re.compile(
        r"m?W\s*(?:/\s*\(?c?m[·\s/]*K\b|[·\s]*c?m\s*\^?-1[·\s]*K\s*\^?-1)"),
}


def _unassessed_fields(entry: dict) -> set[str]:
    """Fields whose absence is unknown cannot contribute to fabrication rate."""
    expected = entry.get("expected")
    if not isinstance(expected, dict):
        raise ValueError("expected 必须是对象")
    if "target_conditions" in entry or "target_conditions" in expected:
        raise ValueError("当前评测器不支持目标样品、温度或方向的条件绑定")
    values = expected.get("values", {})
    if not isinstance(values, dict):
        raise ValueError("expected.values 必须是对象")
    unassessed = expected.get("unassessed_fields", [])
    if not isinstance(unassessed, list) or any(not isinstance(x, str) for x in unassessed):
        raise ValueError("unassessed_fields 必须是字段名列表")
    if len(set(unassessed)) != len(unassessed) or set(unassessed) - EXPECTED_VALUE_KEYS:
        raise ValueError("unassessed_fields 含重复或未知字段")
    if set(unassessed) & set(values):
        raise ValueError("字段不能同时有真值又标记为未审核")
    return set(unassessed)


def formal_problems(entry: dict) -> list[str]:
    """正式金标必须有原文、出处、已审核状态、数值和单位。文件名不算审核证据。"""
    problems = []
    excerpt = str(entry.get("excerpt") or "").strip()
    if not excerpt or excerpt.startswith("(未找到对应检索段落"):
        problems.append("缺少可用原文")
    source = entry.get("source")
    if not isinstance(source, dict):
        problems.append("缺少出处 source")
    else:
        title = str(source.get("title") or "").strip()
        doi = str(source.get("doi") or "").strip()
        if not title and not doi:
            problems.append("出处缺少题名或 DOI")
        if source.get("synthetic") is True:
            problems.append("合成条目不能进入正式金标")
        review = source.get("needs_human_review", None)
        if review is None:
            problems.append("缺少人工审核字段，需显式迁移或标记待审核")
        elif review is True:
            problems.append("待人工审核的草稿不能进入正式金标")
        elif review is not False:
            problems.append("needs_human_review 必须是布尔值")
    values = (entry.get("expected") or {}).get("values")
    if not isinstance(values, dict) or not values:
        problems.append("缺少有效数值")
        return problems
    for param, spec in values.items():
        if param not in EXPECTED_VALUE_KEYS:
            continue
        if not isinstance(spec, dict):
            problems.append(f"{param} 不是对象")
            continue
        text = str(spec.get("text") or "").strip()
        normalized = unicodedata.normalize("NFKC", text).replace("−", "-")
        unit = _ORIGINAL_UNITS.get(param)
        if not text or (unit is not None and unit.search(normalized) is None):
            problems.append(f"{param} 缺少可识别的原文数值或单位")
        si = spec.get("si")
        if isinstance(si, bool) or not isinstance(si, (int, float)) or not math.isfinite(si):
            problems.append(f"{param} 的 si 不是有限数值")
        if "abs_tol" in spec:
            tol = spec["abs_tol"]
            if (isinstance(tol, bool) or not isinstance(tol, (int, float))
                    or not math.isfinite(tol) or tol < 0):
                problems.append(f"{param} 的 abs_tol 必须为非负有限 SI 数值")
    return problems


def load_gold(path: Path, mode: str = "formal") -> list[dict]:
    if mode not in ("formal", "demo"):
        raise SystemExit(f"[gold] 未知模式 {mode}")
    entries = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[gold] 第 {i} 行不是合法 JSON: {exc}")
        if not isinstance(e, dict):
            raise SystemExit(f"[gold] 第 {i} 行必须是 JSON 对象")
        missing = REQUIRED_KEYS - set(e)
        if missing:
            raise SystemExit(f"[gold] 第 {i} 行缺少键: {missing}")
        try:
            _unassessed_fields(e)
        except ValueError as exc:
            raise SystemExit(f"[gold] 第 {i} 行: {exc}") from exc
        for k in e["expected"].get("values", {}):
            if k not in EXPECTED_VALUE_KEYS:
                raise SystemExit(f"[gold] 第 {i} 行出现未知参数 {k},"
                                 f"合法键: {sorted(EXPECTED_VALUE_KEYS)}")
        if mode == "formal":
            problems = formal_problems(e)
            if problems:
                raise SystemExit(f"[gold] 第 {i} 行不能进入正式评测: {problems}")
        entries.append(e)
    return entries


def check_disjoint_papers(development: list[dict], confirmation: list[dict]) -> dict:
    """Check DOI and record IDs before treating two reviewed sets as independent.

    DOI comparisons cannot detect distinct DOI versions of the same study;
    manual study-level deduplication remains necessary.
    """
    doi_sets, id_sets = [], []
    for label, entries in (("开发集", development), ("确认集", confirmation)):
        if not entries:
            raise ValueError(f"{label}为空")
        dois, ids = set(), set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"{label}包含无效记录")
            record_id = entry.get("id")
            if not isinstance(record_id, str) or not record_id.strip():
                raise ValueError(f"{label}记录缺少编号")
            record_id = record_id.strip()
            if record_id in ids:
                raise ValueError(f"{label}记录编号重复: {record_id}")
            ids.add(record_id)
            source = entry.get("source")
            doi = source.get("doi") if isinstance(source, dict) else None
            if not isinstance(doi, str):
                raise ValueError(f"{label}记录 {record_id} 缺少 DOI")
            doi = unquote(doi.strip()).casefold()
            doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", doi)
            if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
                raise ValueError(f"{label}记录 {record_id} 的 DOI 无效")
            dois.add(doi)
        doi_sets.append(dois)
        id_sets.append(ids)
    overlap_ids = id_sets[0] & id_sets[1]
    overlap_dois = doi_sets[0] & doi_sets[1]
    if overlap_ids or overlap_dois:
        raise ValueError(f"开发集与确认集存在重叠: 记录={sorted(overlap_ids)}, DOI={sorted(overlap_dois)}")
    return {"development_papers": len(doi_sets[0]), "confirmation_papers": len(doi_sets[1]),
            "limitation": "DOI 不同仍可能是同一研究，须人工去重"}


def run_extraction(excerpt: str) -> dict:
    """对单条 excerpt 运行真实抽取 + 确定性解析(需要 DEEPSEEK_API_KEY)。"""
    from thermolit import graph as proto
    from thermolit.profiles.thermoelectric import THERMOELECTRIC_PROFILE

    llm = proto._make_llm()
    paper = {"title": "gold", "doi": "gold", "text": excerpt, "source_pass": 0}
    record = proto._extract_one(llm, paper, THERMOELECTRIC_PROFILE)
    audit = THERMOELECTRIC_PROFILE.audit_record(record)
    audit["evidence_required"] = True
    audit["evidence_check"] = record.get("evidence_check")
    audit["evidence_sentences"] = record.get("evidence_sentences")
    audit["extracted_text"] = {key: record.get(key) for key in EXPECTED_VALUE_KEYS}
    return audit


def _supported_by_evidence(audit: dict, param: str, excerpt: str) -> bool:
    """Check the quoted sentence and the original value are present verbatim."""
    if audit.get("evidence_required") is not True:
        return True
    evidence = audit.get("evidence_sentences")
    checks = audit.get("evidence_check")
    values = audit.get("extracted_text")
    if not all(isinstance(item, dict) for item in (evidence, checks, values)):
        return False
    verified = checks.get("verified")
    quote = evidence.get(param)
    value = values.get(param)
    if (not isinstance(verified, list) or param not in verified
            or not isinstance(quote, str) or not quote.strip()
            or not isinstance(value, str) or not value.strip()):
        return False
    def normalize(text):
        return " ".join(text.split())

    raw_value = value.split("@", 1)[0].strip()
    pattern = r"(?<![\w.+\-−])" + re.escape(normalize(raw_value)) + r"(?!\w|\.\d)"
    return (bool(raw_value) and normalize(quote) in normalize(excerpt)
            and re.search(pattern, normalize(quote)) is not None)


def _score_value(got: float, truth: dict) -> dict:
    si = float(truth["si"])
    abs_error = abs(float(got) - si)
    if si == 0.0:
        tol = float(truth.get("abs_tol", 1e-12))
        return {"kind": "zero", "abs_error": abs_error, "ok": abs_error <= tol}
    rel_error = abs_error / abs(si)
    tol = max(1e-12, 0.02 * abs(si))
    return {"kind": "relative", "abs_error": abs_error, "rel_error": rel_error,
            "ok": abs_error <= tol}


def evaluate(entries: list[dict], extract=None) -> dict:
    """每条记录只抽取一次。失败进入分母，不用零编造率把失败说成优良。"""
    extract = extract or run_extraction
    # Validate before any model call, including when called without load_gold.
    for entry in entries:
        _unassessed_fields(entry)
    total_fields = recalled = fabricated = failures = 0
    rel_errors: list[float] = []
    zero_abs: list[float] = []
    zero_fields = 0
    nonfinite_fields = 0
    fab_slots = 0
    records = []

    for entry in entries:
        values = entry["expected"].get("values") or {}
        source = entry.get("source")
        record = {
            "id": entry.get("id"), "status": "ok", "fields": {},
            "source_doi": source.get("doi") if isinstance(source, dict) else None,
            "excerpt_sha256": hashlib.sha256(entry["excerpt"].encode("utf-8")).hexdigest(),
            "evidence": {},
        }
        try:
            audit = extract(entry["excerpt"])
            if not isinstance(audit, dict):
                raise TypeError("抽取结果不是对象")
        except Exception as exc:  # noqa: BLE001 — 失败要计入评测，不能中断整表
            failures += 1
            total_fields += len(values)
            record["status"] = "extract_failed"
            record["error"] = f"{type(exc).__name__}: {exc}"
            records.append(record)
            continue

        for param, truth in values.items():
            total_fields += 1
            got = audit.get(AUDIT_KEY[param])
            quoted = audit.get("evidence_sentences")
            extracted = audit.get("extracted_text")
            record["evidence"][param] = {
                "quote": quoted.get(param) if isinstance(quoted, dict) else None,
                "extracted_text": extracted.get(param) if isinstance(extracted, dict) else None,
                "si": (got if not isinstance(got, bool)
                       and isinstance(got, (int, float)) and math.isfinite(got) else None),
                "verified": _supported_by_evidence(audit, param, entry["excerpt"])
                if audit.get("evidence_required") is True else None,
            }
            if got is None:
                record["fields"][param] = "missing"
                continue
            if isinstance(got, bool) or not isinstance(got, (int, float)) or not math.isfinite(got):
                nonfinite_fields += 1
                record["fields"][param] = "nonfinite"
                continue
            if not _supported_by_evidence(audit, param, entry["excerpt"]):
                record["fields"][param] = "unverified_evidence"
                continue
            si = truth.get("si")
            if isinstance(si, bool) or not isinstance(si, (int, float)) or not math.isfinite(si):
                record["fields"][param] = "invalid_truth"
                continue
            scored = _score_value(got, truth)
            if scored["kind"] == "zero":
                zero_fields += 1
                zero_abs.append(scored["abs_error"])
            else:
                rel_errors.append(scored["rel_error"])
            if scored["ok"]:
                recalled += 1
                record["fields"][param] = "recalled"
            else:
                record["fields"][param] = "mismatch"

        absent = set(EXPECTED_VALUE_KEYS) - set(values) - _unassessed_fields(entry)
        fab_slots += len(absent)
        for param in absent:
            if audit.get(AUDIT_KEY[param]) is not None:
                fabricated += 1
                record["fields"][param] = "fabricated"
        records.append(record)

    n_entries = len(entries)
    return {
        "fields_total": total_fields,
        "field_recall": round(recalled / total_fields, 4) if total_fields else None,
        "median_rel_error": round(statistics.median(rel_errors), 4) if rel_errors else None,
        "zero_value_fields": zero_fields,
        "nonfinite_fields": nonfinite_fields,
        "median_zero_abs_error": round(statistics.median(zero_abs), 6) if zero_abs else None,
        "fabrication_rate": round(fabricated / fab_slots, 4) if fab_slots else None,
        "extract_failures": failures,
        "failure_rate": round(failures / n_entries, 4) if n_entries else None,
        "n_entries": n_entries,
        "denominators": {
            "fields_total": total_fields,
            "relative_error_fields": len(rel_errors),
            "zero_value_fields": zero_fields,
            "nonfinite_fields": nonfinite_fields,
            "fabrication_slots": fab_slots,
            "entries": n_entries,
        },
        "records": records,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ThermoLit-Surveyor 金标评测")
    ap.add_argument("--gold", type=Path, required=True, help="金标 JSONL 路径")
    ap.add_argument("--mode", choices=["formal", "demo"], default="formal",
                    help="formal 拒绝草稿；demo 允许待审核记录")
    ap.add_argument("--validate", action="store_true", help="仅校验格式,不调用 LLM")
    ap.add_argument("--development-gold", type=Path, default=None,
                    help="核验与 --gold 确认集的 DOI 和记录编号是否重叠")
    ap.add_argument("--out", type=Path, default=None, help="结果 JSON 输出路径")
    args = ap.parse_args()

    entries = load_gold(args.gold, mode=args.mode)
    print(f"[gold] 载入 {len(entries)} 条金标记录（{args.mode}）")

    if args.development_gold:
        development = load_gold(args.development_gold, mode=args.mode)
        try:
            split = check_disjoint_papers(development, entries)
        except ValueError as exc:
            raise SystemExit(f"[gold] 数据分组检查失败: {exc}") from exc
        print(f"[gold] DOI 分组检查通过: 开发 {split['development_papers']} 篇，确认 {split['confirmation_papers']} 篇；{split['limitation']}")

    if args.validate:
        print("[gold] 格式校验通过(--validate)")
        return 0

    results = evaluate(entries)
    text = json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False)
    print(text)

    out = args.out or Path("eval/results") / f"{datetime.now(timezone.utc):%Y%m%d_%H%M}_{args.gold.stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"[eval] 结果写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
