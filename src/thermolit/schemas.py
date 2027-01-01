"""schemas.py — Pure-stdlib extraction schema validation and evidence checking."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Dict, Optional

EXTRACTION_VALUE_FIELDS = (
    "material_system", "zT_value", "seebeck_coefficient",
    "thermal_conductivity", "electrical_conductivity",
    "carrier_concentration", "mobility", "key_claim",
)


@dataclass
class ExtractionRecord:
    """Normalized structured extraction result for a single paper excerpt."""

    material_system: Optional[str] = None
    zT_value: Optional[str] = None
    seebeck_coefficient: Optional[str] = None
    thermal_conductivity: Optional[str] = None
    electrical_conductivity: Optional[str] = None
    carrier_concentration: Optional[str] = None
    mobility: Optional[str] = None
    temperature_k: Optional[float] = None
    key_claim: Optional[str] = None
    evidence_sentences: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def validate_extraction(data: object) -> tuple[Optional[dict], Optional[str]]:
    """Validate LLM extraction output; returns (normalized_dict, None) or (None, error)."""
    if not isinstance(data, dict):
        return None, f"输出必须是 JSON 对象,得到 {type(data).__name__}"
    errors: list[str] = []
    values: dict = {}
    for key in EXTRACTION_VALUE_FIELDS:
        raw = data.get(key)
        if raw is None or isinstance(raw, str):
            values[key] = raw.strip() if isinstance(raw, str) else None
        else:
            errors.append(f"{key}: expected string or null, got {type(raw).__name__}")
    raw_temp = data.get("temperature_k")
    if raw_temp is None:
        values["temperature_k"] = None
    elif isinstance(raw_temp, bool):
        errors.append("temperature_k: expected finite number or null, got bool")
    else:
        try:
            temp = float(raw_temp)
            if not math.isfinite(temp):
                raise ValueError("non-finite")
            values["temperature_k"] = temp
        except (TypeError, ValueError):
            errors.append(f"temperature_k: unable to parse float from {raw_temp!r}")
    raw_ev = data.get("evidence_sentences")
    if raw_ev is None:
        values["evidence_sentences"] = {}
    elif isinstance(raw_ev, dict):
        ev: Dict[str, str] = {}
        for k, v in raw_ev.items():
            if not isinstance(k, str) or not isinstance(v, str):
                errors.append(f"evidence_sentences.{k}: key and value must be strings")
            else:
                ev[k.strip()] = v.strip()
        values["evidence_sentences"] = ev
    else:
        errors.append(f"evidence_sentences: expected dict or null, got {type(raw_ev).__name__}")
    if errors:
        return None, f"schema 校验失败({len(errors)} 处): {'; '.join(errors[:5])}"
    return ExtractionRecord(**values).to_dict(), None


def _norm_ws(text: str) -> str:
    return " ".join(str(text).split())


def check_evidence(data: dict, excerpt: str) -> Dict[str, list]:
    """Verify quoted sentences appear verbatim (whitespace-normalized) in excerpt."""
    src = _norm_ws(excerpt)
    verified, unverified = [], []
    for name, quote in (data.get("evidence_sentences") or {}).items():
        if quote:
            (verified if _norm_ws(quote) in src else unverified).append(name)
    return {"verified": verified, "unverified": unverified}
