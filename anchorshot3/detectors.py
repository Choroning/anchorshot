"""S3 학습형 탐지기: 모델을 직접 돌리지 않고 Sightengine API 한 번으로 AI 생성 점수와 얼굴 합성(딥페이크) 점수를 받는다.

SIGHTENGINE_API_USER·SIGHTENGINE_API_SECRET이 있을 때만 사진을 Sightengine으로 보낸다. 없으면 검사하지 않은 것으로 남긴다.
"""
from __future__ import annotations

import os
from typing import Any

SIGHTENGINE_URL = "https://api.sightengine.com/1.0/check.json"
MODELS = "genai,deepfake"


def enabled() -> bool:
    return bool(os.environ.get("SIGHTENGINE_API_USER") and os.environ.get("SIGHTENGINE_API_SECRET"))


def _score(v: Any) -> float | None:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return None


def sightengine(data: bytes, filename: str = "", mime: str = "image/jpeg") -> dict[str, Any]:
    if not enabled():
        return {"checked": False, "reason": "SIGHTENGINE_API_USER·SECRET 없음"}
    import httpx
    from .facts import strip_metadata
    clean = strip_metadata(data, mime)
    if not clean:
        return {"checked": False, "reason": "메타데이터를 떼지 못해 보내지 않음"}
    data, mime = clean
    try:
        r = httpx.post(SIGHTENGINE_URL, timeout=30, files={"media": ("upload", data, mime)},
                       data={"models": MODELS, "api_user": os.environ["SIGHTENGINE_API_USER"],
                             "api_secret": os.environ["SIGHTENGINE_API_SECRET"]})
        j = r.json()
    except Exception as e:
        return {"checked": False, "reason": type(e).__name__}
    if j.get("status") != "success":
        return {"checked": False, "reason": str((j.get("error") or {}).get("message") or j.get("status"))[:200]}
    t = j.get("type") or {}
    return {"checked": True, "ai_generated": _score(t.get("ai_generated")), "deepfake": _score(t.get("deepfake")),
            "generators": {k: v for k, v in (t.get("ai_generators") or {}).items() if _score(v) and v >= 0.5}}


def evaluate(se: dict[str, Any], r: float) -> list[dict[str, Any]]:
    """점수는 손실 반영 계수 r로 줄인다. 재압축이 심할수록 학습형 탐지기의 판단이 흔들리기 때문이다."""
    items: list[dict[str, Any]] = []
    if not se.get("checked"):
        return items
    s = se.get("ai_generated")
    if s is not None:
        pts = -25 if s >= 0.9 else -10 if s >= 0.6 else 5 if s <= 0.2 else 0
        if pts:
            gens = ", ".join(se.get("generators") or {})
            items.append({"code": "ai_detector", "label": "AI 생성 탐지(Sightengine)", "points": round(pts * r, 1),
                          "kind": "정황" if pts < 0 else "보강",
                          "detail": f"점수 {s:.2f}{f', 생성기 추정 {gens}' if gens else ''}, 손실 반영 계수 {r}"})
    d = se.get("deepfake")
    if d is not None:
        pts = -25 if d >= 0.8 else -10 if d >= 0.5 else 0
        if pts:
            items.append({"code": "deepfake", "label": "얼굴 합성 탐지(Sightengine)", "points": round(pts * r, 1),
                          "kind": "정황", "detail": f"점수 {d:.2f}, 손실 반영 계수 {r}"})
    return items
