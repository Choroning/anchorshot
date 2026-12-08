"""Sensor-noise residual and local noise-floor inconsistency signal.

Global residual_std measures high-frequency energy across the whole frame
(retained for backward compatibility). Local inconsistency compares the
noise-residual energy across an 8x8 spatial grid to flag regions whose noise
floor diverges sharply from the rest of the image (a common splicing trace).
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

MAX_SIDE = 2000
GRID = 8
SUSPICIOUS_BELOW = 1.5  # 미보정 — 전역 참고용 임계값
LOCAL_Z_ABOVE = 4.2
LOCAL_RATIO_ABOVE = 3.0
MIN_LOCAL_RESIDUAL = 4.0


def score(img: Image.Image) -> dict:
    """Return global residual_std and local noise-floor inconsistency metrics."""
    small = img.copy()
    small.thumbnail((MAX_SIDE, MAX_SIDE))
    gray = np.asarray(small.convert("L"), dtype=np.float32)
    blurred = np.asarray(
        small.convert("L").filter(ImageFilter.GaussianBlur(radius=2)), dtype=np.float32
    )
    residual = gray - blurred
    residual_std = float(residual.std())

    h, w = residual.shape
    bh, bw = max(1, h // GRID), max(1, w // GRID)
    block_stds = []
    for r in range(GRID):
        y0 = r * bh
        y1 = h if r == GRID - 1 else (r + 1) * bh
        for c in range(GRID):
            x0 = c * bw
            x1 = w if c == GRID - 1 else (c + 1) * bw
            patch = residual[y0:y1, x0:x1]
            if patch.size > 0:
                block_stds.append(float(patch.std()))

    arr = np.asarray(block_stds, dtype=np.float32)
    median_b = float(np.median(arr)) if arr.size else 0.0
    mean_b = float(arr.mean()) if arr.size else 0.0
    std_b = float(arr.std()) if arr.size else 0.0
    max_b = float(arr.max()) if arr.size else 0.0
    local_ratio = max_b / max(median_b, 0.5)
    local_z = (max_b - mean_b) / (std_b + 1e-6)
    local_suspicious = (
        max_b >= MIN_LOCAL_RESIDUAL
        and local_ratio >= LOCAL_RATIO_ABOVE
        and local_z >= LOCAL_Z_ABOVE
    )

    return {
        "checked": True,
        "residual_std": round(residual_std, 3),
        "suspicious": residual_std < SUSPICIOUS_BELOW,
        "local_ratio": round(local_ratio, 2),
        "local_z": round(local_z, 2),
        "local_suspicious": bool(local_suspicious),
    }
