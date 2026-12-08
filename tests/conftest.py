"""시험용 사진 생성기. 무늬가 많은 합성 장면으로 특징점이 충분히 나오게 한다."""
from __future__ import annotations

import io
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import piexif
import pytest
from PIL import Image, ImageDraw, PngImagePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["ANCHORSHOT_WEATHER"] = "0"  # 시험은 외부 날씨 조회 없이

KST = timezone(timedelta(hours=9))


def scene(seed: int, w: int = 2000, h: int = 1500) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = (rng.random((h // 50, w // 50, 3)) * 255).astype(np.uint8)
    img = Image.fromarray(base).resize((w, h), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    for _ in range(260):
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        s = int(rng.integers(10, 120))
        col = tuple(int(c) for c in rng.integers(0, 255, 3))
        if rng.random() < 0.5:
            d.rectangle([x, y, x + s, y + s // 2], fill=col, outline=(0, 0, 0))
        else:
            d.ellipse([x, y, x + s, y + s], fill=col, outline=(255, 255, 255))
    return img


def jpeg(img: Image.Image, q: int = 95, exif: bytes | None = None) -> bytes:
    b = io.BytesIO()
    if exif:
        img.save(b, "JPEG", quality=q, exif=exif)
    else:
        img.save(b, "JPEG", quality=q)
    return b.getvalue()


def camera_exif(make="samsung", model="SM-S911N", taken: datetime | None = None,
                thumb_from: Image.Image | None = None, software: str | None = None) -> bytes:
    taken = taken or datetime(2026, 12, 7, 9, 0, tzinfo=KST)
    zeroth = {piexif.ImageIFD.Make: make.encode(), piexif.ImageIFD.Model: model.encode()}
    if software:
        zeroth[piexif.ImageIFD.Software] = software.encode()
    exif_ifd = {piexif.ExifIFD.DateTimeOriginal: taken.strftime("%Y:%m:%d %H:%M:%S").encode(),
                piexif.ExifIFD.OffsetTimeOriginal: b"+09:00"}
    d = {"0th": zeroth, "Exif": exif_ifd, "GPS": {}, "1st": {}, "thumbnail": None}
    if thumb_from is not None:
        t = thumb_from.copy()
        t.thumbnail((320, 240))
        tb = io.BytesIO()
        t.save(tb, "JPEG", quality=80)
        d["thumbnail"] = tb.getvalue()
        d["1st"] = {piexif.ImageIFD.JPEGInterchangeFormat: 0, piexif.ImageIFD.JPEGInterchangeFormatLength: 0}
    return piexif.dump(d)


def camera_photo(seed=1, q=95, **kw) -> bytes:
    img = scene(seed)
    return jpeg(img, q, camera_exif(thumb_from=kw.pop("thumb_from", img), **kw))


def recompressed(data: bytes, q: int = 85, long_side: int = 1600) -> bytes:
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((long_side, long_side))
    return jpeg(img, q)


def png(img: Image.Image, text: dict | None = None) -> bytes:
    b = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    for k, v in (text or {}).items():
        info.add_text(k, v)
    img.save(b, "PNG", pnginfo=info)
    return b.getvalue()


@pytest.fixture
def received():
    return datetime(2026, 12, 7, 10, 0, tzinfo=KST)


@pytest.fixture
def event_time():
    return datetime(2026, 12, 7, 8, 30, tzinfo=KST)
