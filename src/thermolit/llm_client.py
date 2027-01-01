"""llm_client.py — Pure-stdlib OpenAI-compatible chat client and run-scoped usage tracking."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from typing import Any, Dict, List, Optional

from thermolit.config import is_configured


@dataclass
class SimpleMessage:
    content: str
    role: str = "user"
    usage_metadata: Optional[Dict[str, int]] = None

    @property
    def type(self) -> str:
        return "human" if self.role == "user" else self.role

    def model_dump(self, mode: str = "json") -> dict:
        return {"role": self.role, "content": self.content}


class UsageTracker:
    """Thread-safe accumulator for token counts and request totals."""

    def __init__(self) -> None:
        self._lock = Lock()
        self.input_tokens = 0
        self.output_tokens = 0
        self.requests = 0

    def observe(self, message: Any) -> None:
        usage = getattr(message, "usage_metadata", None) or {}
        with self._lock:
            self.input_tokens += int(usage.get("input_tokens") or 0)
            self.output_tokens += int(usage.get("output_tokens") or 0)
            self.requests += 1

    def as_dict(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "requests": self.requests,
        }


class _TrackingLLM:
    """Invoke proxy recording usage_metadata into a UsageTracker."""

    def __init__(self, inner: Any, tracker: UsageTracker) -> None:
        self._inner = inner
        self._tracker = tracker

    def invoke(self, messages: Any, **kwargs: Any) -> Any:
        res = self._inner.invoke(messages, **kwargs)
        self._tracker.observe(res)
        return res


class _RunStats(dict):
    def __init__(self) -> None:
        super().__init__(llm_cache_hits=0, llm_cache_misses=0)
        self.lock = Lock()


_active_tracker: ContextVar[Optional[UsageTracker]] = ContextVar(
    "thermolit_tracker", default=None)
_cache_stats: ContextVar[Optional[_RunStats]] = ContextVar(
    "thermolit_cache_stats", default=None)


class OpenAICompatibleClient:
    """Minimal stdlib client for OpenAI-compatible /chat/completions endpoints."""

    def __init__(self, api_key: str, base_url: str, model: str,
                 temperature: float = 0.0, timeout: float = 90.0) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.timeout = timeout

    def _endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def invoke(self, messages: List[Any], **kwargs: Any) -> SimpleMessage:
        if not is_configured(self.api_key):
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")
        payload_messages = []
        for msg in messages:
            if isinstance(msg, dict):
                payload_messages.append({"role": msg.get("role", "user"),
                                         "content": str(msg.get("content", ""))})
            else:
                role = getattr(msg, "role", "user")
                payload_messages.append({"role": "user" if role == "human" else role,
                                         "content": str(msg.content)})
        body = {
            "model": self.model,
            "messages": payload_messages,
            "temperature": kwargs.get("temperature", self.temperature),
        }
        req = urllib.request.Request(
            self._endpoint(),
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"LLM HTTP {exc.code}: {detail}") from exc
        choice = (data.get("choices") or [{}])[0]
        content = str((choice.get("message") or {}).get("content") or "")
        usage = data.get("usage") or {}
        usage_meta = {
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
        }
        return SimpleMessage(content=content, role="assistant", usage_metadata=usage_meta)
