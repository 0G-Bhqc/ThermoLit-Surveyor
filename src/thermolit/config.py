"""config.py — Environment configuration with zero-dependency .env loading."""
from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv_stdlib(path: Path = Path(".env")) -> None:
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            os.environ.setdefault(key, val)


_load_dotenv_stdlib()

# Search provider settings (defaults to free OpenAlex; optional: crossref, sciverse)
THERMOLIT_PROVIDER = os.getenv("THERMOLIT_PROVIDER", "openalex")
SCIVERSE_TOKEN = os.getenv("SCIVERSE_TOKEN", "")
THERMOLIT_MAILTO = os.getenv("THERMOLIT_MAILTO", "thermolit-surveyor@users.noreply.github.com")

# LLM settings (OpenAI-compatible /chat/completions endpoint)
LLM_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
LLM_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
LLM_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.0"))

# Pipeline tuning
SEARCH_TOP_K = int(os.getenv("SEARCH_TOP_K", "3"))
NUM_FOLLOWUP_QUERIES = int(os.getenv("NUM_FOLLOWUP_QUERIES", "2"))
MAX_EXCERPT_CHARS = int(os.getenv("MAX_EXCERPT_CHARS", "3500"))
LLM_MAX_CONCURRENCY = int(os.getenv("LLM_MAX_CONCURRENCY", "4"))
LLM_REQUEST_RETRIES = int(os.getenv("LLM_REQUEST_RETRIES", "3"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# SQLite result cache path (disabled when empty)
THERMOLIT_CACHE = os.getenv("THERMOLIT_CACHE", "")


def is_configured(value: str) -> bool:
    """Return True when credential is non-empty and not a template placeholder."""
    return bool(value) and not value.startswith(("YOUR_", "your_"))
