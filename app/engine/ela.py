"""Error Level Analysis (ELA) for JPEG splicing and local manipulation detection.

Re-saves a JPEG at a fixed reference quality and measures the spatial error
distribution across an 8x8 block grid. An untouched JPEG compressed uniformly
shows broadly uniform error across similar textures, whereas a region pasted
from a different source or edited and re-saved stands out with markedly higher
localized error.
"""
from __future__ import annotations

import io
from typing import Any

import numpy as np
from PIL import Image

MAX_SIDE = 1600
GRID = 8
REF_QUALITY = 90

# Conservative thresholds calibrated against authentic photos and spliced samples
# so already-low-error or uniform images do not trigger false positives.
MIN_MAX_BLOCK_ERROR = 3.0
MIN_DELTA_OVER_MEDIAN = 2.4
MIN_ANOMALY_RATIO = 3.5
MIN_Z_SCORE = 4.0


def _ela_diff(img: Image.Image, *, quality: int = REF_QUALITY, max_side: int = MAX_SIDE) -> np.ndarray:
    work = img.convert("RGB")
    if max(work.size) > max_side:
        work = work.copy()
        work.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    work.save(buf, "JPEG", quality=quality, subsampling=0)
    resaved = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    a = np.asarray(work, dtype=np.float32)
    b = np.asarray(resaved, dtype=np.float32)
    return np.abs(a - b).mean(axis=2)


def analyze(img: Image.Image, *, fmt: str = "JPEG", quality: int = REF_QUALITY) -> dict[str, Any]:
    """Return structured ELA metrics and localized anomaly detection."""
    if fmt.upper() not in ("JPEG", "MPO"):
        return {"checked": False, "reason": "JPEG 전용 분석", "suspicious": False}
    w, h = img.size
    if min(w, h) < 64:
        return {"checked": False, "reason": "해상도 부족", "suspicious": False}

    diff = _ela_diff(img, quality=quality)
    dh, dw = diff.shape
    bh, bw = max(1, dh // GRID), max(1, dw // GRID)

    blocks = np.zeros((GRID, GRID), dtype=np.float32)
    for r in range(GRID):
        y0 = r * bh
        y1 = dh if r == GRID - 1 else (r + 1) * bh
        for c in range(GRID):
            x0 = c * bw
            x1 = dw if c == GRID - 1 else (c + 1) * bw
            blocks[r, c] = float(diff[y0:y1, x0:x1].mean())

    flat = blocks.ravel()
    mean_err = float(flat.mean())
    median_err = float(np.median(flat))
    std_err = float(flat.std())
    max_idx = int(np.argmax(flat))
    max_r, max_c = divmod(max_idx, GRID)
    max_err = float(flat[max_idx])
    p95_err = float(np.percentile(flat, 95))

    ratio = max_err / max(median_err, 0.5)
    z_score = (max_err - mean_err) / (std_err + 1e-6)
    delta = max_err - median_err

    suspicious = (
        max_err >= MIN_MAX_BLOCK_ERROR
        and delta >= MIN_DELTA_OVER_MEDIAN
        and ratio >= MIN_ANOMALY_RATIO
        and z_score >= MIN_Z_SCORE
    )

    return {
        "checked": True,
        "quality": quality,
        "mean_error": round(mean_err, 3),
        "median_block_error": round(median_err, 3),
        "p95_block_error": round(p95_err, 3),
        "max_block_error": round(max_err, 3),
        "anomaly_ratio": round(ratio, 2),
        "z_score": round(z_score, 2),
        "hotspot": {
            "x": round(max_c / GRID, 3),
            "y": round(max_r / GRID, 3),
            "w": round(1 / GRID, 3),
            "h": round(1 / GRID, 3),
        },
        "suspicious": bool(suspicious),
    }


def render_heatmap(
    img: Image.Image,
    *,
    quality: int = REF_QUALITY,
    scale: float = 15.0,
    max_side: int = 1200,
) -> bytes:
    """Render an amplified colorized ELA heatmap as JPEG bytes."""
    diff = _ela_diff(img, quality=quality, max_side=max_side)
    norm = np.clip(diff * scale, 0.0, 255.0) / 255.0

    # Simple dark-navy -> cyan -> yellow -> red forensic colormap (no matplotlib needed)
    r = np.clip(2.0 * norm - 0.5, 0.0, 1.0)
    g = np.clip(1.0 - np.abs(2.0 * norm - 1.1), 0.0, 1.0) * (norm > 0.05)
    b = np.clip(1.0 - 2.0 * norm, 0.0, 1.0) * (0.25 + 0.75 * (norm > 0.02))

    rgb = np.stack([r, g, b], axis=-1)
    rgb_u8 = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(rgb_u8, mode="RGB").save(out, "JPEG", quality=88)
    return out.getvalue()
