"""Extraction tests on real generated files (EXIF via piexif, C2PA via c2pa-python)."""
import io

import piexif
from PIL import Image

from app.engine.extract import extract_facts
from app.engine.jpegq import estimate_quality


def _jpeg(quality=92, exif=None, size=(1200, 900)):
    img = Image.new("RGB", size, (110, 130, 150))
    for x in range(0, size[0], 40):
        for y in range(0, size[1], 40):
            img.putpixel((x, y), (255, 255, 255))
    buf = io.BytesIO()
    kw = {"quality": quality}
    if exif:
        kw["exif"] = exif
    img.save(buf, "JPEG", **kw)
    return buf.getvalue()


def _exif_bytes(lat=36.2920, lng=127.4010):
    def dms(v):
        d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60 * 100)
        return ((d, 1), (m, 1), (s, 100))
    return piexif.dump({
        "0th": {piexif.ImageIFD.Make: b"samsung", piexif.ImageIFD.Model: b"SM-S928N",
                piexif.ImageIFD.Software: b"S928NKSU2AXB1", piexif.ImageIFD.DateTime: b"2026:04:10 10:41:07"},
        "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2026:04:10 10:41:07", piexif.ExifIFD.OffsetTimeOriginal: b"+09:00"},
        "GPS": {piexif.GPSIFD.GPSLatitudeRef: b"N", piexif.GPSIFD.GPSLatitude: dms(lat),
                piexif.GPSIFD.GPSLongitudeRef: b"E", piexif.GPSIFD.GPSLongitude: dms(lng)},
    })


def test_exif_fields_and_gps():
    f = extract_facts(_jpeg(exif=_exif_bytes()), "20260410_104107.jpg")
    assert f["make"] == "samsung" and f["model"] == "SM-S928N"
    assert f["taken_at"] == "2026-04-10T10:41:07+09:00"
    assert abs(f["gps"]["lat"] - 36.2920) < 1e-3 and abs(f["gps"]["lng"] - 127.4010) < 1e-3
    assert f["mime"] == "image/jpeg" and len(f["sha256"]) == 64 and len(f["phash"]) == 16


def test_stripped_file_has_no_exif():
    f = extract_facts(_jpeg(quality=80), "KakaoTalk_20260410_1.jpg")
    assert not f["make"] and f["taken_at"] is None and f["gps"] is None


def test_jpeg_quality_estimate_tracks_encoder_setting():
    for q in (60, 75, 80, 90, 95):
        est = extract_facts(_jpeg(quality=q))["jpeg_quality"]
        assert abs(est - q) <= 3, (q, est)
    assert estimate_quality(None) is None


def test_phash_stable_under_recompression():
    import imagehash
    a = extract_facts(_jpeg(quality=95))["phash"]
    b = extract_facts(_jpeg(quality=70))["phash"]
    assert imagehash.hex_to_hash(a) - imagehash.hex_to_hash(b) <= 6


def _scene(size=(1024, 768)):
    import random
    from PIL import ImageDraw
    import numpy as np
    from PIL import ImageFilter
    rnd = random.Random(7)
    # generated images are textured; flat colour fields cannot carry a DWT-DCT mark
    noise = np.random.default_rng(7).integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
    img = Image.fromarray(noise).filter(ImageFilter.GaussianBlur(2))
    d = ImageDraw.Draw(img)
    for _ in range(60):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        d.ellipse([x, y, x + rnd.randrange(30, 300), y + rnd.randrange(30, 300)],
                  fill=(rnd.randrange(255), rnd.randrange(255), rnd.randrange(255)))
    return img


def test_open_sdxl_watermark_read_on_original_png():
    from app.engine.watermark import embed_sdxl
    buf = io.BytesIO(); embed_sdxl(_scene()).save(buf, "PNG")
    f = extract_facts(buf.getvalue(), "image.png")
    assert f["watermark"]["found"] == "Stable Diffusion XL 기본 워터마크"


def test_open_watermark_lost_after_recompression():
    """Why intake matters: re-sent copies lose the watermark."""
    from app.engine.watermark import embed_sdxl
    buf = io.BytesIO(); embed_sdxl(_scene()).save(buf, "JPEG", quality=80)
    assert extract_facts(buf.getvalue(), "forwarded.jpg")["watermark"]["found"] is None


def test_noise_residual_is_computed_and_does_not_force_fail():
    """미보정 참고 지표라 ai_label 판정(FAIL)을 좌우하면 안 된다."""
    from app.engine.checks import PASS, check_ai_label
    f = extract_facts(_jpeg())
    assert f["noise"]["checked"] is True
    assert isinstance(f["noise"]["residual_std"], float)
    assert check_ai_label(f, {}).status == PASS


def test_frequency_peakiness_is_computed_and_does_not_force_fail():
    """미보정 참고 지표라 ai_label 판정(FAIL)을 좌우하면 안 된다."""
    from app.engine.checks import PASS, check_ai_label
    f = extract_facts(_jpeg())
    assert f["freq"]["checked"] is True
    assert isinstance(f["freq"]["peakiness"], float)
    assert check_ai_label(f, {}).status == PASS


def test_clean_image_has_no_watermark():
    buf = io.BytesIO(); _scene().save(buf, "PNG")
    assert extract_facts(buf.getvalue())["watermark"]["found"] is None


def test_c2pa_history_lists_each_step_in_order_with_app_and_actions():
    """REA로 본 Verify의 프로세스 패널처럼, 부모→자식 순서로 앱과 작업이 펼쳐져야 한다."""
    from app import c2pa_svc
    from app.engine.checks import WARN, check_edits
    first = c2pa_svc.sign(_jpeg(), "image/jpeg", signer="camera", title="orig.jpg", assertions=[],
                          intent="create", generator="Test Camera",
                          actions=[{"action": "c2pa.created",
                                    "digitalSourceType": "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture"}])
    second = c2pa_svc.sign(first, "image/jpeg", signer="camera", title="edited.jpg", assertions=[],
                           intent="edit", generator="Test Editor",
                           actions=[{"action": "c2pa.color_adjustments"}, {"action": "c2pa.cropped"}])
    m = c2pa_svc.read_manifest(second, "image/jpeg")
    apps = [s["app"] for s in m["history"]]
    assert apps.index("Test Camera 1.0") < apps.index("Test Editor 1.0")
    editor = next(s for s in m["history"] if s["app"].startswith("Test Editor"))
    assert {"색 보정", "자르기"} <= {a["label"] for a in editor["actions"]}
    assert all(a["desc"] for a in editor["actions"] if a["action"] != "c2pa.opened")
    r = check_edits({"c2pa": m}, {})
    assert r.status == WARN and "제작 이력" in r.detail and "Test Editor" in r.detail


def test_captured_original_needs_single_created_action_like_verify():
    """REA로 읽은 Verify isCapturedMedia 규칙: 활성 기록의 작업이 촬영 created 1건일 때만 촬영 원본."""
    from app import c2pa_svc
    from app.engine.checks import PASS, WARN, check_c2pa
    cap = "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture"
    original = c2pa_svc.sign(_jpeg(), "image/jpeg", signer="camera", title="o.jpg", assertions=[], intent="create",
                             generator="Test Camera", actions=[{"action": "c2pa.created", "digitalSourceType": cap}])
    m = c2pa_svc.read_manifest(original, "image/jpeg")
    assert m["captured_original"] is True
    assert check_c2pa({"c2pa": m}, {}).status == PASS
    edited = c2pa_svc.sign(original, "image/jpeg", signer="camera", title="e.jpg", assertions=[], intent="edit",
                           generator="Test Editor", actions=[{"action": "c2pa.cropped"}])
    m2 = c2pa_svc.read_manifest(edited, "image/jpeg")
    assert m2["capture"] is True and m2["captured_original"] is False
    r = check_c2pa({"c2pa": m2}, {})
    assert r.status == WARN and "편집" in r.title


def test_actions_label_versions_parameters_fallback_and_inference_flag():
    from app import c2pa_svc
    from app.engine.checks import WARN, check_edits
    cap = "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture"
    v2 = {"assertions": [{"label": "c2pa.actions.v2", "data": {
        "actions": [{"action": "c2pa.created", "parameters": {"digitalSourceType": cap}}],
        "metadata": {"com.adobe.inference": True}}}]}
    assert c2pa_svc._is_captured_original(v2) is True
    assert c2pa_svc._has_inference(v2) is True
    two = {"assertions": [{"label": "c2pa.actions", "data": {
        "actions": [{"action": "c2pa.created", "digitalSourceType": cap}, {"action": "c2pa.edited"}]}}]}
    assert c2pa_svc._is_captured_original(two) is False
    assert c2pa_svc._has_inference(two) is False
    r = check_edits({"c2pa": {"ai_inference": True}}, {})
    assert r.status == WARN and "com.adobe.inference" in r.detail
