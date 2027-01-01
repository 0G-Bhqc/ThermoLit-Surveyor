"""doi.py — DOI validation against doi.org Handle API using pure stdlib urllib."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Dict, List

_HANDLE_API = "https://doi.org/api/handles/{doi}"
_TIMEOUT_S = 10
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_PLACEHOLDERS = {"n/a", "none", "", "unknown", "null"}


def normalize_doi(doi: str) -> str:
    return (
        (doi or "")
        .strip()
        .lower()
        .removeprefix("https://doi.org/")
        .removeprefix("http://dx.doi.org/")
    )


def extract_dois(records: List[dict], hypotheses: List[dict] | None = None) -> List[str]:
    """Collect unique valid-syntax DOIs from records and hypothesis evidence."""
    seen: set[str] = set()
    out: List[str] = []
    candidates: List[str] = [str(rec.get("doi", "")) for rec in (records or [])]
    for hyp in hypotheses or []:
        for d in hyp.get("evidence_dois", []) or []:
            candidates.append(str(d))
    for raw in candidates:
        doi = normalize_doi(raw)
        if doi in _PLACEHOLDERS or not _DOI_RE.match(doi):
            continue
        if doi not in seen:
            seen.add(doi)
            out.append(doi)
    return out


def check_dois(dois: List[str], max_check: int = 50) -> Dict[str, Dict[str, object]]:
    """Batch-check DOIs via doi.org Handle API; returns {doi: {status, http}}."""
    results: Dict[str, Dict[str, object]] = {}
    for doi in dois[:max_check]:
        status, code = "unknown", 0
        req = urllib.request.Request(
            _HANDLE_API.format(doi=doi),
            headers={"Accept": "application/json", "User-Agent": "ThermoLit-Surveyor/0.7"},
        )
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
                code = getattr(resp, "status", 200)
                if code == 200:
                    raw = resp.read()
                    payload = json.loads(raw.decode("utf-8")) if raw else {}
                    status = "ok" if payload.get("responseCode") == 1 else "missing"
                elif code == 404:
                    status = "missing"
                elif code == 429:
                    results[doi] = {"status": "unknown", "http": code}
                    break
        except urllib.error.HTTPError as exc:
            code = exc.code
            if code == 404:
                status = "missing"
            elif code == 429:
                results[doi] = {"status": "unknown", "http": code}
                break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            status, code = "unknown", 0
        results[doi] = {"status": status, "http": code}
    return results


def summarize(results: Dict[str, Dict[str, object]]) -> Dict[str, List[str]]:
    """Group check_dois output into ok / missing / unknown lists."""
    summary: Dict[str, List[str]] = {"ok": [], "missing": [], "unknown": []}
    for doi, info in results.items():
        summary[str(info["status"])].append(doi)
    return summary
