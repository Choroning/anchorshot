"""EXIF embedded thumbnail vs. main image consistency check.

Cameras often embed a small JPEG thumbnail in EXIF IFD1. Many editors modify
or splice the main image without regenerating that thumbnail. Comparing the
perceptual hash of the main image against the embedded thumbnail across all
90-degree rotations yields a deterministic tampering signal when they diverge.
"""
from __future__ import annotations

import io
from typing import Any

import imagehash
import piexif
from PIL import Image

MISMATCH_THRESHOLD = 18  # of 64 pHash bits


def check_exif_thumbnail(data: bytes, norm_img: Image.Image) -> dict[str, Any]:
    """Compare EXIF IFD1 embedded thumbnail against the orientation-normalized image."""
    try:
        exif_dict = piexif.load(data)
    except Exception:
        return {"present": False, "checked": True, "mismatch": False}

    thumb_bytes = exif_dict.get("thumbnail")
    if not thumb_bytes:
        return {"present": False, "checked": True, "mismatch": False}

    try:
        thumb = Image.open(io.BytesIO(thumb_bytes)).convert("RGB")
    except Exception:
        return {"present": True, "checked": False, "mismatch": False, "reason": "썸네일 디코딩 실패"}

    main_hash = imagehash.phash(norm_img)
    distances = [
        int(main_hash - imagehash.phash(thumb.rotate(angle, expand=True)))
        for angle in (0, 90, 180, 270)
    ]
    min_dist = min(distances)

    mw, mh = norm_img.size
    tw, th = thumb.size
    main_ar = max(mw, mh) / max(min(mw, mh), 1)
    thumb_ar = max(tw, th) / max(min(tw, th), 1)
    ar_diff = abs(main_ar - thumb_ar) / max(thumb_ar, 1e-6)

    mismatch = min_dist > MISMATCH_THRESHOLD
    return {
        "present": True,
        "checked": True,
        "thumb_size": [tw, th],
        "distance": min_dist,
        "aspect_diff": round(ar_diff, 3),
        "mismatch": bool(mismatch),
    }
