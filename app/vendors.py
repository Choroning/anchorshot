"""Vendor provenance APIs, enabled only when the operator supplies an API key.

OpenAI Content Provenance API checks OpenAI's own C2PA and SynthID signals.
It does not detect other companies' models, so "not_detected" is not evidence
of a real photo. Uploads leave the server, hence key-gated and intake-only.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

OPENAI_URL = "https://api.openai.com/v1/content_provenance_checks"
OPENAI_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
FIELDS = ("outcome", "validation_state", "issuer", "model", "generated_at")


def openai_enabled() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY")) and os.environ.get("ANCHORSHOT_OPENAI_PROVENANCE", "1") != "0"


def openai_check(data: bytes, mime: str, filename: str | None = None, timeout: float = 20) -> dict[str, Any] | None:
    if not openai_enabled():
        return None
    if mime not in OPENAI_TYPES:
        return {"checked": False, "reason": "지원하지 않는 형식"}
    try:
        r = httpx.post(OPENAI_URL, headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                       files={"file": (filename or "upload", data, mime)}, timeout=timeout)
    except Exception as e:
        return {"checked": False, "reason": type(e).__name__}
    if r.status_code != 200:
        return {"checked": False, "reason": f"HTTP {r.status_code}"}
    out: dict[str, Any] = {"checked": True, "c2pa": None, "synthid": None}
    for x in (r.json().get("results") or []):
        if x.get("type") in ("c2pa", "synthid"):
            out[x["type"]] = {k: x.get(k) for k in FIELDS if k in x}
    return out
