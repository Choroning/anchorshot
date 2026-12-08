"""Turn uploaded bytes into a flat, JSON-serializable `facts` dict.

Everything here is factual extraction (what the file says about itself); the
judgement lives in checks.py so it can be unit-tested with synthetic facts.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import imagehash
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:  # pragma: no cover
    pass

from .jpegq import estimate_quality
from . import forensics, trustmark_reader, watermark
from ..config import MAX_IMAGE_PIXELS

MIME_BY_FORMAT = {
    "JPEG": "image/jpeg", "MPO": "image/jpeg", "PNG": "image/png", "HEIF": "image/heic",
    "WEBP": "image/webp", "AVIF": "image/avif", "TIFF": "image/tiff", "GIF": "image/gif",
}

# EXIF tag ids
T_MAKE, T_MODEL, T_SOFTWARE, T_DATETIME = 0x010F, 0x0110, 0x0131, 0x0132
T_EXIF_IFD, T_GPS_IFD = 0x8769, 0x8825
T_DT_ORIG, T_DT_DIGI, T_OFFSET_ORIG, T_OFFSET = 0x9003, 0x9004, 0x9011, 0x9010
T_LENS_MODEL = 0xA434

_XMP_RE = re.compile(rb"<x:xmpmeta.*?</x:xmpmeta>", re.S)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rational(v) -> float:
    try:
        return float(v)
    except TypeError:
        n, d = v
        return n / d if d else 0.0


def _dms(vals, ref) -> float | None:
    try:
        d, m, s = (_rational(x) for x in vals)
    except Exception:
        return None
    deg = d + m / 60 + s / 3600
    if isinstance(ref, bytes):
        ref = ref.decode(errors="ignore")
    if ref and ref.strip().upper() in ("S", "W"):
        deg = -deg
    return deg


def _clean(s: Any) -> str | None:
    if s is None:
        return None
    if isinstance(s, bytes):
        s = s.decode("utf-8", errors="ignore")
    s = str(s).replace("\x00", "").strip()
    return s or None


def parse_exif_datetime(value: str | None, offset: str | None) -> datetime | None:
    if not value:
        return None
    try:
        naive = datetime.strptime(value.strip()[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    tz = timezone(timedelta(hours=9))  # assume KST when the camera wrote no offset
    if offset:
        m = re.match(r"([+-])(\d{2}):?(\d{2})", offset.strip())
        if m:
            sign = 1 if m.group(1) == "+" else -1
            tz = timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))
    return naive.replace(tzinfo=tz)


def _xmp_fields(data: bytes) -> dict[str, Any]:
    m = _XMP_RE.search(data[: 4 * 1024 * 1024]) or _XMP_RE.search(data[-1024 * 1024:])
    if not m:
        return {}
    x = m.group(0).decode("utf-8", errors="ignore")
    out: dict[str, Any] = {"present": True}
    dst = re.search(r"DigitalSourceType(?:=\"|>)([^\"<]+)", x)
    if dst:
        out["digital_source_type"] = dst.group(1).rstrip("/").rsplit("/", 1)[-1]
    tool = re.search(r"CreatorTool(?:=\"|>)([^\"<]+)", x)
    if tool:
        out["creator_tool"] = tool.group(1)
    agents = re.findall(r"softwareAgent(?:=\"|>)([^\"<]+)", x)
    if agents:
        out["history_agents"] = sorted(set(agents))
    if "photoshop:History" in x:
        out["photoshop_history"] = True
    return out


def extract_facts(data: bytes, filename: str | None = None) -> dict[str, Any]:
    facts: dict[str, Any] = {
        "filename": filename or "",
        "size": len(data),
        "sha256": sha256_hex(data),
    }
    img = Image.open(io.BytesIO(data))
    fmt = (img.format or "").upper()
    if fmt not in ("JPEG", "PNG", "HEIF", "WEBP", "AVIF"):
        raise ValueError("지원하지 않는 사진 형식입니다.")
    if img.width * img.height > MAX_IMAGE_PIXELS:
        raise ValueError("사진은 1600만 화소 이하로 올려 주세요.")
    facts["format"] = fmt
    facts["mime"] = MIME_BY_FORMAT.get(fmt, "application/octet-stream")
    facts["width"], facts["height"] = img.size

    exif = img.getexif()
    exif_ifd = exif.get_ifd(T_EXIF_IFD) if exif else {}
    gps_ifd = exif.get_ifd(T_GPS_IFD) if exif else {}
    facts["exif_present"] = bool(exif) and len(exif) > 0
    facts["make"] = _clean(exif.get(T_MAKE)) if exif else None
    facts["model"] = _clean(exif.get(T_MODEL)) if exif else None
    facts["software"] = _clean(exif.get(T_SOFTWARE)) if exif else None
    facts["lens"] = _clean(exif_ifd.get(T_LENS_MODEL))
    dt_orig = _clean(exif_ifd.get(T_DT_ORIG)) or _clean(exif_ifd.get(T_DT_DIGI))
    off = _clean(exif_ifd.get(T_OFFSET_ORIG)) or _clean(exif_ifd.get(T_OFFSET))
    taken = parse_exif_datetime(dt_orig, off)
    modified = parse_exif_datetime(_clean(exif.get(T_DATETIME)) if exif else None, off)
    facts["taken_at"] = taken.isoformat() if taken else None
    facts["modified_at"] = modified.isoformat() if modified else None
    lat = _dms(gps_ifd.get(2), gps_ifd.get(1)) if gps_ifd.get(2) else None
    lng = _dms(gps_ifd.get(4), gps_ifd.get(3)) if gps_ifd.get(4) else None
    facts["gps"] = {"lat": lat, "lng": lng} if lat is not None and lng is not None else None

    facts["jpeg_quality"] = estimate_quality(getattr(img, "quantization", None)) if fmt in ("JPEG", "MPO") else None

    text_chunks = {}
    if fmt == "PNG":
        for k, v in (getattr(img, "text", {}) or {}).items():
            text_chunks[k] = str(v)[:500]
    facts["png_text"] = text_chunks
    facts["xmp"] = _xmp_fields(data)

    # Perceptual hashes on an orientation-normalized copy
    try:
        norm = ImageOps.exif_transpose(img)
    except Exception:
        norm = img
    norm = norm.convert("RGB")
    facts["watermark"] = watermark.read(norm)
    facts["trustmark"] = trustmark_reader.read(norm)
    fx = forensics.analyze(data, norm, fmt=fmt)
    facts["forensics"] = fx
    facts["noise"] = fx["noise"]
    facts["freq"] = fx["freq"]
    facts["phash"] = str(imagehash.phash(norm))
    facts["dhash"] = str(imagehash.dhash(norm))
    return facts


def make_preview(data: bytes, max_side: int = 1600, quality: int = 86) -> bytes:
    img = Image.open(io.BytesIO(data))
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality)
    return out.getvalue()
