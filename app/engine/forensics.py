"""Unified explainable image forensics orchestrator.

Combines deterministic structural forensics (EXIF thumbnail mismatch) with
signal-level manipulation indicators (JPEG ELA localized error, local noise
inconsistency, and FFT frequency peakiness) into one structured summary.
"""
from __future__ import annotations

from typing import Any

from PIL import Image

from . import ela, freq, noise, thumbnail


def analyze(data: bytes, norm_img: Image.Image, *, fmt: str) -> dict[str, Any]:
    """Run all forensic analyzers and return a JSON-serializable summary."""
    ela_res = ela.analyze(norm_img, fmt=fmt)
    thumb_res = thumbnail.check_exif_thumbnail(data, norm_img)
    noise_res = noise.score(norm_img)
    freq_res = freq.score(norm_img)

    signals: list[str] = []
    if thumb_res.get("mismatch"):
        signals.append(
            f"EXIF 내장 썸네일과 본문 이미지 불일치(지문 차이 {thumb_res['distance']}/64)"
        )
    if ela_res.get("suspicious"):
        signals.append(
            f"ELA 재압축 오차 국소 이상(최대 블록 {ela_res['max_block_error']}, 중앙값 대비 {ela_res['anomaly_ratio']}배)"
        )
    if noise_res.get("local_suspicious"):
        signals.append(
            f"국소 센서 노이즈 불일치(중앙값 대비 {noise_res['local_ratio']}배, z={noise_res['local_z']})"
        )

    return {
        "ela": ela_res,
        "thumbnail": thumb_res,
        "noise": noise_res,
        "freq": freq_res,
        "signals": signals,
        "suspicious": bool(signals),
    }
