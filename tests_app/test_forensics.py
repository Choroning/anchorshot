"""Unit tests for explainable image forensics (ELA, EXIF thumbnail, local noise)."""
import io

import numpy as np
import piexif
from PIL import Image, ImageDraw, ImageFilter

from app.engine import checks as C
from app.engine import ela, forensics, thumbnail
from app.engine.extract import extract_facts


def _textured_image(size=(800, 600), seed=42) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = rng.integers(80, 180, (size[1], size[0], 3), dtype=np.uint8)
    img = Image.fromarray(base).filter(ImageFilter.GaussianBlur(radius=3))
    draw = ImageDraw.Draw(img)
    for i in range(0, size[0], 100):
        draw.rectangle([i, 0, i + 40, size[1]], fill=(90 + (i % 80), 110, 140))
    return img


def _save_jpeg(img: Image.Image, quality: int = 85, exif: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    kw = {"quality": quality}
    if exif:
        kw["exif"] = exif
    img.save(buf, "JPEG", **kw)
    return buf.getvalue()


def test_clean_jpeg_ela_not_suspicious_and_heatmap_renders():
    img = _textured_image()
    data = _save_jpeg(img, quality=90)
    f = extract_facts(data, "clean.jpg")
    fx = f["forensics"]
    assert fx["ela"]["checked"] is True
    assert fx["ela"]["suspicious"] is False
    heatmap = ela.render_heatmap(img)
    hm = Image.open(io.BytesIO(heatmap))
    assert hm.format == "JPEG" and hm.size == img.size


def test_spliced_high_detail_patch_detected_by_ela_and_local_noise():
    # Base image compressed at lower quality, then a fresh sharp noisy patch is spliced in and saved at Q=98
    base_bytes = _save_jpeg(_textured_image(seed=1), quality=65)
    spliced = Image.open(io.BytesIO(base_bytes)).convert("RGB")
    rng = np.random.default_rng(99)
    patch = Image.fromarray(rng.integers(0, 255, (100, 100, 3), dtype=np.uint8))
    spliced.paste(patch, (100, 100))
    data = _save_jpeg(spliced, quality=98)

    f = extract_facts(data, "spliced.jpg")
    fx = f["forensics"]
    assert fx["ela"]["suspicious"] is True
    assert fx["noise"]["local_suspicious"] is True
    assert fx["suspicious"] is True
    r = C.check_edits(f, {})
    assert r.status == C.WARN
    assert "ELA" in r.detail


def test_png_skips_ela_cleanly():
    buf = io.BytesIO()
    _textured_image().save(buf, "PNG")
    f = extract_facts(buf.getvalue(), "shot.png")
    assert f["forensics"]["ela"]["checked"] is False
    assert f["forensics"]["ela"]["suspicious"] is False


def test_exif_thumbnail_matching_and_rotated_not_flagged():
    img = _textured_image(seed=5)
    thumb = img.copy()
    thumb.thumbnail((160, 120))
    # Rotate thumbnail 90 degrees to verify rotation invariance
    thumb_bytes = _save_jpeg(thumb.rotate(90, expand=True), quality=80)
    exif = piexif.dump({
        "0th": {piexif.ImageIFD.Make: b"Canon"},
        "1st": {piexif.ImageIFD.Compression: 6},
        "thumbnail": thumb_bytes,
    })
    data = _save_jpeg(img, quality=92, exif=exif)

    res = thumbnail.check_exif_thumbnail(data, Image.open(io.BytesIO(data)).convert("RGB"))
    assert res["present"] is True and res["checked"] is True
    assert res["mismatch"] is False


def test_exif_thumbnail_mismatch_detected_and_reported_in_edits():
    original = _textured_image(seed=10)
    thumb = original.copy()
    thumb.thumbnail((160, 120))
    thumb_bytes = _save_jpeg(thumb, quality=80)

    # Completely different image carries the old EXIF thumbnail
    replaced = Image.new("RGB", (800, 600), (20, 20, 20))
    draw = ImageDraw.Draw(replaced)
    draw.ellipse([200, 100, 600, 500], fill=(240, 60, 60))
    draw.rectangle([50, 400, 750, 560], fill=(240, 220, 40))

    exif = piexif.dump({
        "0th": {piexif.ImageIFD.Make: b"Nikon"},
        "1st": {piexif.ImageIFD.Compression: 6},
        "thumbnail": thumb_bytes,
    })
    data = _save_jpeg(replaced, quality=92, exif=exif)

    f = extract_facts(data, "tampered.jpg")
    tb = f["forensics"]["thumbnail"]
    assert tb["present"] is True and tb["mismatch"] is True
    assert tb["distance"] > thumbnail.MISMATCH_THRESHOLD
    r = C.check_edits(f, {})
    assert r.status == C.WARN
    assert "EXIF 내장 썸네일" in r.detail


def test_forensics_orchestrator_returns_structured_summary():
    img = _textured_image(seed=3)
    data = _save_jpeg(img, quality=90)
    res = forensics.analyze(data, img, fmt="JPEG")
    assert set(res.keys()) == {"ela", "thumbnail", "noise", "freq", "signals", "suspicious"}
