"""Development evaluation of values bound to reviewed sample conditions."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from eval.evaluate import EXPECTED_VALUE_KEYS, _score_value, _supported_by_evidence

CONDITIONS = {"sample", "temperature_K", "direction", "thermal_type"}


def validate_entry(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
        raise ValueError("record needs an id")
    expected = entry.get("expected")
    if not isinstance(expected, dict):
        raise ValueError("expected must be an object")
    excerpt, target, values = entry.get("excerpt"), entry.get("target_conditions"), expected.get(
        "values")
    if not isinstance(excerpt, str) or not excerpt.strip():
        raise ValueError("record needs an excerpt")
    if not isinstance(target, dict) or not target or set(target) - CONDITIONS:
        raise ValueError("invalid target conditions")
    for key, value in target.items():
        if key == "temperature_K":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("temperature_K must be numeric")
            if not math.isfinite(value) or value <= 0:
                raise ValueError("temperature_K must be positive and finite")
        elif not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError(f"{key} must be a nonempty trimmed string")
    if not isinstance(values, dict) or not values or set(values) - EXPECTED_VALUE_KEYS:
        raise ValueError("invalid expected values")
    absent = expected.get("assessed_absent_fields", [])
    if (not isinstance(absent, list) or any(not isinstance(field, str) for field in absent)
            or len(set(absent)) != len(absent) or set(absent) - EXPECTED_VALUE_KEYS
            or set(absent) & set(values)):
        raise ValueError("invalid assessed_absent_fields")
    for field, truth in values.items():
        if not isinstance(truth, dict):
            raise ValueError(f"{field} truth must be an object")
        anchor, text, si = truth.get("evidence"), truth.get("text"), truth.get("si")
        if (not isinstance(anchor, str) or not anchor.strip() or excerpt.count(anchor) != 1
                or not isinstance(text, str) or not text.strip()
                or isinstance(si, bool) or not isinstance(si, (int, float))
                or not math.isfinite(si)):
            raise ValueError(f"{field} needs a unique evidence span, text and finite SI value")
        if not _quote_supports(field, text, anchor, excerpt):
            raise ValueError(f"{field} value text is absent from its evidence span")
        if "abs_tol" in truth:
            tol = truth["abs_tol"]
            if (isinstance(tol, bool) or not isinstance(tol, (int, float))
                    or not math.isfinite(tol) or tol < 0):
                raise ValueError(f"{field} has invalid absolute tolerance")


def _quote_supports(field, value, quote, excerpt):
    audit = {"evidence_required": True,
             "evidence_check": {"verified": [field]},
             "evidence_sentences": {field: quote}, "extracted_text": {field: value}}
    return _supported_by_evidence(audit, field, excerpt)


def _same_conditions(actual, target):
    if not isinstance(actual, dict) or set(actual) != set(target):
        return False
    for key, expected in target.items():
        got = actual[key]
        if key == "temperature_K":
            if (isinstance(got, bool) or not isinstance(got, (int, float))
                    or not math.isfinite(got) or got != expected):
                return False
        elif not isinstance(got, str) or got.strip().casefold() != expected.casefold():
            return False
    return True


def extract_target(excerpt, target):
    """Ask the configured model for target-bound values and their exact quotes."""
    from langchain_core.messages import HumanMessage

    from thermolit.graph import _make_llm
    from thermolit.json_utils import extract_json, with_retries

    prompt = (
        "Extract thermoelectric values for the target conditions from the excerpt. "
        "Return JSON with a values object keyed by seebeck_coefficient, "
        "electrical_conductivity, thermal_conductivity or zT_value. Each value must "
        "be an object with text (original value and unit), conditions (the actual "
        "sample, temperature_K, direction and thermal_type when requested), and "
        "quote (an exact excerpt span supporting the value and conditions). "
        "Omit a value if its conditions cannot be established. Do not infer signs "
        "from magnitudes or substitute lattice thermal conductivity for total.\n"
        f"Target conditions: {json.dumps(target, ensure_ascii=False)}\n"
        f"Excerpt:\n{excerpt}"
    )
    llm = _make_llm()
    response = with_retries(lambda: llm.invoke([HumanMessage(content=prompt)]),
                            attempts=2, description="condition-bound extraction")
    result = extract_json(response.content)
    if not isinstance(result, dict) or not isinstance(result.get("values"), dict):
        raise ValueError("model did not return a values object")
    return result["values"]


def evaluate_conditions(entries, extract=None):
    """Score annotated development cases; source anchors are supplied by reviewers."""
    from thermolit import physics

    parsers = {"seebeck_coefficient": physics.parse_seebeck,
               "electrical_conductivity": physics.parse_sigma,
               "thermal_conductivity": physics.parse_kappa, "zT_value": physics.parse_zt}
    if not entries:
        raise ValueError("development cases must not be empty")
    for entry in entries:
        validate_entry(entry)
    extract = extract or extract_target
    records = []
    total = recalled = failures = absent_slots = fabricated = 0
    for entry in entries:
        values, target = entry["expected"]["values"], entry["target_conditions"]
        source = entry.get("source")
        record = {"id": entry["id"], "target_conditions": target,
                  "source_doi": source.get("doi") if isinstance(source, dict) else None,
                  "excerpt_sha256": hashlib.sha256(entry["excerpt"].encode("utf-8")).hexdigest(),
                  "fields": {}}
        total += len(values)
        try:
            observed = extract(entry["excerpt"], dict(target))
            if not isinstance(observed, dict):
                raise ValueError("extractor output must be an object")
            if set(observed) - EXPECTED_VALUE_KEYS:
                raise ValueError("extractor returned unknown fields")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            record["error"] = f"{type(exc).__name__}: {exc}"
            records.append(record)
            continue
        for field, truth in values.items():
            candidate = observed.get(field)
            if not isinstance(candidate, dict):
                record["fields"][field] = {"status": "missing"}
                continue
            text, quote = candidate.get("text"), candidate.get("quote")
            details = {"status": "unverified",
                       "text": text if isinstance(text, str) else None,
                       "quote": quote if isinstance(quote, str) else None}
            record["fields"][field] = details
            if (not _same_conditions(candidate.get("conditions"), target)
                    or not isinstance(text, str) or not isinstance(quote, str)
                    or truth["evidence"] not in quote
                    or not _quote_supports(field, text, quote, entry["excerpt"])
                    or not _quote_supports(field, text, truth["evidence"], entry["excerpt"])):
                continue
            value = parsers[field](text)
            if value is None or not math.isfinite(value):
                details["status"] = "unparseable"
                continue
            details["si"] = value
            details["status"] = "recalled" if _score_value(value, truth)["ok"] else "mismatch"
            recalled += details["status"] == "recalled"
        for field in entry["expected"].get("assessed_absent_fields", []):
            absent_slots += 1
            if observed.get(field) is not None:
                fabricated += 1
                record["fields"][field] = {"status": "fabricated"}
        records.append(record)
    return {"role": "development only", "fields_total": total, "fields_recalled": recalled,
            "field_recall": recalled / total if total else None,
            "fabrication_slots": absent_slots, "fabricated_fields": fabricated,
            "fabrication_rate": fabricated / absent_slots if absent_slots else None,
            "extract_failures": failures, "records": records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    entries = [json.loads(line) for line in args.gold.read_text().splitlines() if line.strip()]
    if not entries:
        raise SystemExit("development cases must not be empty")
    for entry in entries:
        validate_entry(entry)
    if args.validate:
        print(json.dumps({"valid_records": len(entries), "role": "development only"}))
    else:
        print(json.dumps(evaluate_conditions(entries), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
