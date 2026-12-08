"""Open invisible-watermark readers.

Closed generators expose verification only through their own tools (e.g. a
vendor checking its own SynthID marks). Open-weight Stable Diffusion reference
pipelines embed a documented DWT-DCT watermark instead, which anyone can read —
but only on the untouched file: JPEG re-compression or resizing destroys it.
That fragility is exactly why AnchorShot reads files at intake, before they
are forwarded.

Readers are pluggable; a vendor API (e.g. SynthID) slots in as another reader
when one is publicly available.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image
from ..config import PUBLIC_MODE

try:
    from imwatermark import WatermarkDecoder
except Exception:  # pragma: no cover - optional dependency
    WatermarkDecoder = None

# Stability AI generative-models (SDXL) reference watermark, 48 bits
SDXL_BITS = [int(b) for b in bin(0b101100111110110010010000011110111011000110011110)[2:]]
MAX_PIXELS = 4_000_000 if PUBLIC_MODE else 16_000_000


@dataclass
class Reader:
    name: str
    kind: str
    length: int
    expect: object
    min_match: int = 0


READERS = [
    Reader("Stable Diffusion XL 기본 워터마크", "bits", 48, SDXL_BITS, min_match=45),
    Reader("Stable Diffusion 2 기본 워터마크", "bytes", 32, b"SDV2"),
    Reader("Stable Diffusion 1 기본 워터마크", "bytes", 136, b"StableDiffusionV1"),
]


def available() -> bool:
    return WatermarkDecoder is not None


def read(img: Image.Image) -> dict:
    """Return {'checked': bool, 'found': name|None, 'readers': [...]}."""
    names = [r.name for r in READERS]
    if WatermarkDecoder is None:
        return {"checked": False, "found": None, "readers": names}
    w, h = img.size
    if w * h > MAX_PIXELS or min(w, h) < 256:
        return {"checked": False, "found": None, "readers": names}
    from anchorshot3.provenance import dwtdct_bits   # 라이브러리와 같은 비트를 한 번의 변환으로 낸다(속도)
    bgr = np.array(img.convert("RGB"))[:, :, ::-1].copy()
    bits = dwtdct_bits(bgr, [r.length for r in READERS])
    for r in READERS:
        if r.kind == "bits":
            match = sum(int(a) == b for a, b in zip(bits[r.length], r.expect))
            if match >= r.min_match:
                return {"checked": True, "found": r.name, "match": f"{match}/{r.length}", "readers": names}
        elif bytes(np.packbits(bits[r.length])[:r.length // 8]) == r.expect:
            return {"checked": True, "found": r.name, "readers": names}
    return {"checked": True, "found": None, "readers": names}


def embed_sdxl(img: Image.Image) -> Image.Image:
    """Test/seed helper: apply the SDXL reference watermark (as the pipeline does)."""
    from imwatermark import WatermarkEncoder
    enc = WatermarkEncoder()
    enc.set_watermark("bits", SDXL_BITS)
    bgr = np.array(img.convert("RGB"))[:, :, ::-1].copy()
    out = enc.encode(bgr, "dwtDct")
    return Image.fromarray(out[:, :, ::-1])
