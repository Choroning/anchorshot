"""파일이 스스로 말하는 사실(형식·크기·EXIF·XMP·JPEG 품질·내장 썸네일)을 뽑는다. 판단은 하지 않는다."""
from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import imagehash
import piexif
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:  # pragma: no cover
    pass

MIME_BY_FORMAT = {
    "JPEG": "image/jpeg", "MPO": "image/jpeg", "PNG": "image/png", "HEIF": "image/heic",
    "WEBP": "image/webp", "AVIF": "image/avif",
}
SUPPORTED = set(MIME_BY_FORMAT)
MAX_PIXELS = 60_000_000

T_MAKE, T_MODEL, T_SOFTWARE, T_DATETIME = 0x010F, 0x0110, 0x0131, 0x0132
T_EXIF_IFD, T_GPS_IFD = 0x8769, 0x8825
T_DT_ORIG, T_DT_DIGI, T_OFFSET_ORIG, T_OFFSET = 0x9003, 0x9004, 0x9011, 0x9010
T_MAKERNOTE = 0x927C

_XMP_RE = re.compile(rb"<x:xmpmeta.*?</x:xmpmeta>", re.S)

# IJG 표준 휘도 양자화 테이블(기존 앵커샷 jpegq.py와 같은 방식으로 품질을 역산한다)
STD_LUMINANCE = [
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
]
_STD_SUM = sum(STD_LUMINANCE)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# 외부 API에는 픽셀만 보낸다: 제보자 GPS·기기·시각이 담긴 블록은 떼고, 픽셀은 다시 인코딩하지 않는다
_JPEG_DROP = {0xE1, 0xEB, 0xEC, 0xED, 0xFE}   # APP1(EXIF·XMP) APP11(C2PA) APP12 APP13(IPTC) COM
_PNG_DROP = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME", b"caBX"}


def _strip_jpeg(data: bytes) -> bytes | None:
    out, i = bytearray(data[:2]), 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xDA:   # 스캔 시작부터 끝까지는 픽셀이라 그대로 둔다
            return bytes(out + data[i:])
        size = int.from_bytes(data[i + 2:i + 4], "big")
        if marker not in _JPEG_DROP:
            out += data[i:i + 2 + size]
        i += 2 + size
    return None


def _strip_png(data: bytes) -> bytes | None:
    out, i = bytearray(data[:8]), 8
    while i + 8 <= len(data):
        size = int.from_bytes(data[i:i + 4], "big")
        kind = data[i + 4:i + 8]
        if kind not in _PNG_DROP:
            out += data[i:i + 12 + size]
        i += 12 + size
        if kind == b"IEND":
            return bytes(out)
    return None


def strip_metadata(data: bytes, mime: str = "image/jpeg") -> tuple[bytes, str] | None:
    """(메타데이터를 뗀 바이트, MIME). 떼지 못하면 None — 호출한 쪽은 원본을 보내지 않는다."""
    if data[:2] == b"\xff\xd8":
        clean = _strip_jpeg(data)
        return (clean, "image/jpeg") if clean else None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        clean = _strip_png(data)
        return (clean, "image/png") if clean else None
    try:   # HEIC·WebP 등은 무손실 PNG로 옮겨 픽셀만 남긴다
        with Image.open(io.BytesIO(data)) as im:
            buf = io.BytesIO()
            im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(buf, "PNG")
        return buf.getvalue(), "image/png"
    except Exception:
        return None


def estimate_jpeg_quality(quantization: dict | None) -> int | None:
    if not quantization:
        return None
    table = quantization.get(0)
    if table is None:
        table = next(iter(quantization.values()), None)
    if not table or len(table) < 64:
        return None
    s = sum(table[:64]) * 100.0 / _STD_SUM
    if s <= 0:
        return 100
    q = (200.0 - s) / 2.0 if s <= 100 else 5000.0 / s
    return max(1, min(100, round(q)))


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
    tz = timezone(timedelta(hours=9))  # 시간대가 없으면 한국 시각으로 본다
    if offset:
        m = re.match(r"([+-])(\d{2}):?(\d{2})", offset.strip())
        if m:
            sign = 1 if m.group(1) == "+" else -1
            tz = timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))
    return naive.replace(tzinfo=tz)


def _gps(gps_ifd: dict) -> list[float] | None:
    def deg(vals, ref) -> float | None:
        try:
            d, m, s = (float(x[0]) / float(x[1]) if isinstance(x, tuple) else float(x) for x in vals)
        except Exception:
            return None
        v = d + m / 60 + s / 3600
        r = ref.decode(errors="ignore") if isinstance(ref, bytes) else (ref or "")
        return -v if r.strip().upper() in ("S", "W") else v

    if not (gps_ifd and gps_ifd.get(2) and gps_ifd.get(4)):
        return None
    lat, lng = deg(gps_ifd.get(2), gps_ifd.get(1)), deg(gps_ifd.get(4), gps_ifd.get(3))
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    return [round(lat, 6), round(lng, 6)]


def _xmp(data: bytes) -> dict[str, Any]:
    m = _XMP_RE.search(data[: 4 * 1024 * 1024]) or _XMP_RE.search(data[-1024 * 1024:])
    if not m:
        return {}
    x = m.group(0).decode("utf-8", errors="ignore")
    out: dict[str, Any] = {"present": True}
    tk = re.search(r'x:xmptk="([^"]+)"', x)
    if tk:
        out["toolkit"] = tk.group(1)
    dst = re.search(r"DigitalSourceType(?:=\"|>)([^\"<]+)", x)
    if dst:
        out["digital_source_type"] = dst.group(1).rstrip("/").rsplit("/", 1)[-1]
    tool = re.search(r"CreatorTool(?:=\"|>)([^\"<]+)", x)
    if tool:
        out["creator_tool"] = tool.group(1)
    agents = re.findall(r"softwareAgent(?:=\"|>)([^\"<]+)", x)
    if agents:
        out["history_agents"] = sorted(set(agents))
    return out


def _thumbnail(data: bytes, norm: Image.Image) -> dict[str, Any]:
    """EXIF 내장 미리보기와 본 사진을 pHash로 비교한다(기존 앵커샷 thumbnail.py 방식)."""
    try:
        thumb_bytes = piexif.load(data).get("thumbnail")
    except Exception:
        return {"present": False}
    if not thumb_bytes:
        return {"present": False}
    try:
        thumb = Image.open(io.BytesIO(thumb_bytes)).convert("RGB")
    except Exception:
        return {"present": True, "checked": False}
    main = imagehash.phash(norm)
    dist = min(int(main - imagehash.phash(thumb.rotate(a, expand=True))) for a in (0, 90, 180, 270))
    return {"present": True, "checked": True, "distance": dist, "size": list(thumb.size)}


def load_image(data: bytes) -> tuple[Image.Image, Image.Image]:
    img = Image.open(io.BytesIO(data))
    fmt = (img.format or "").upper()
    if fmt not in SUPPORTED:
        raise ValueError(f"지원하지 않는 형식: {fmt or '알 수 없음'}")
    if img.width * img.height > MAX_PIXELS:
        raise ValueError("화소 수가 너무 큽니다.")
    try:
        norm = ImageOps.exif_transpose(img)
    except Exception:
        norm = img
    return img, norm.convert("RGB")


def extract(data: bytes, filename: str | None = None) -> dict[str, Any]:
    img, norm = load_image(data)
    fmt = (img.format or "").upper()
    exif = img.getexif()
    exif_ifd = exif.get_ifd(T_EXIF_IFD) if exif else {}
    gps_ifd = exif.get_ifd(T_GPS_IFD) if exif else {}
    dt_orig = _clean(exif_ifd.get(T_DT_ORIG)) or _clean(exif_ifd.get(T_DT_DIGI))
    off = _clean(exif_ifd.get(T_OFFSET_ORIG)) or _clean(exif_ifd.get(T_OFFSET))
    taken = parse_exif_datetime(dt_orig, off)
    facts: dict[str, Any] = {
        "filename": filename or "",
        "size": len(data),
        "sha256": sha256_hex(data),
        "format": fmt,
        "mime": MIME_BY_FORMAT.get(fmt, "application/octet-stream"),
        "width": img.width,
        "height": img.height,
        "exif_present": bool(exif) and len(exif) > 0,
        "make": _clean(exif.get(T_MAKE)) if exif else None,
        "model": _clean(exif.get(T_MODEL)) if exif else None,
        "software": _clean(exif.get(T_SOFTWARE)) if exif else None,
        "makernote": bool(exif_ifd.get(T_MAKERNOTE)),
        "taken_at": taken.isoformat() if taken else None,
        "gps": bool(gps_ifd.get(2) and gps_ifd.get(4)),
        "gps_coords": _gps(gps_ifd),
        "jpeg_quality": estimate_jpeg_quality(getattr(img, "quantization", None)) if fmt in ("JPEG", "MPO") else None,
        "png_text": {k: str(v)[:300] for k, v in (getattr(img, "text", {}) or {}).items()} if fmt == "PNG" else {},
        "xmp": _xmp(data),
        "thumbnail": _thumbnail(data, norm) if fmt in ("JPEG", "MPO") else {"present": False},
        "phash": str(imagehash.phash(norm)),
    }
    from .metadata_checks import editor_traces  # 손실 진단도 편집 프로그램 흔적을 쓴다
    facts["_editors"] = editor_traces(facts)
    return facts
