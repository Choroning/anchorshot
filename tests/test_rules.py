"""손실 등급·메타데이터 규칙·판정 경계: 기대값은 docs/DESIGN.md 2-2, 2-4, 2-5에서 가져왔다."""
from datetime import datetime, timedelta

from PIL import Image

from anchorshot3 import facts, loss, metadata_checks, scoring
from conftest import KST, camera_exif, camera_photo, jpeg, png, recompressed, scene

NO_PROV = {"c2pa": {"present": False}}


def level(data):
    return loss.diagnose(facts.extract(data)).level


def test_loss_levels():
    orig = camera_photo()
    assert level(orig) == "L0"                                   # 카메라 원본
    assert level(camera_photo(q=75)) == "L1"                     # 카메라 기록 + 낮은 품질
    assert level(recompressed(orig, 85, 1600)) == "L2"           # 메신저 1회
    assert level(recompressed(orig, 60, 1280)) == "L3"           # 여러 번 재압축
    assert level(png(scene(3, 1179, 2556))) == "L4"              # 화면 크기 PNG = 스크린샷
    assert level(png(scene(3, 1024, 1024))) == "L1"              # 카메라 기록 없는 무손실 형식


def test_loss_penalty_and_r():
    r = loss.diagnose(facts.extract(recompressed(camera_photo(), 85, 1600)))
    assert (r.penalty, r.r) == (-10, 0.5)


def _codes(data, received, event_time=None):
    f = facts.extract(data)
    l = loss.diagnose(f).as_dict()
    return {i["code"]: i["points"] for i in metadata_checks.check(f, l, NO_PROV, received, event_time)}


def test_time_after_receipt(received):
    data = camera_photo(taken=received + timedelta(hours=2))
    assert _codes(data, received)["time_after_receipt"] == -20


def test_taken_before_event(received, event_time):
    data = camera_photo(taken=event_time - timedelta(days=3))
    assert _codes(data, received, event_time)["taken_before_event"] == -20


def test_profile_format_png_with_camera_exif(received):
    img = scene(5)
    data = png(img)
    # PNG에 카메라 기록을 넣는다(메타데이터 이식 흉내)
    import io
    b = io.BytesIO()
    img.save(b, "PNG", exif=camera_exif(thumb_from=None))
    assert _codes(b.getvalue(), received)["profile_format"] == -15


def test_profile_quality_and_editor_trace(received):
    img = scene(6)
    data = jpeg(img, 75, camera_exif(thumb_from=img, software="ExifTool 12.70"))
    c = _codes(data, received)
    assert c["profile_quality"] == -15
    assert c["editor_trace"] == -10


def test_thumbnail_mismatch(received):
    data = camera_photo(seed=7, thumb_from=scene(99))
    assert _codes(data, received)["thumb_mismatch"] == -15


def test_camera_original_bonus(received):
    assert _codes(camera_photo(seed=8), received)["camera_original"] == 10


def test_editor_resave_is_not_camera_original(received):
    img = scene(9)
    data = jpeg(img, 95, camera_exif(thumb_from=img, software="Adobe Photoshop Express 15.4"))
    assert level(data) == "L1"
    c = _codes(data, received)
    assert c["editor_trace"] == -10 and "camera_original" not in c


def test_l0_without_thumbnail_gets_no_bonus(received):
    img = scene(10)
    data = jpeg(img, 95, camera_exif(thumb_from=None))
    assert level(data) == "L0"
    assert "camera_original" not in _codes(data, received)     # 대조할 미리보기가 없으면 가점 없음


def test_c2pa_expired_is_not_tamper():
    base = {"present": True, "ai_generated": False}
    assert scoring.danger_from_provenance({"c2pa": {**base, "failures": ["signingCredential.expired"]}}) == []
    d = scoring.danger_from_provenance({"c2pa": {**base, "failures": ["assertion.dataHash.mismatch"]}})
    assert [x["code"] for x in d] == ["c2pa_tampered"]


def _decide(points, decisive=None, original=None, level="L0"):
    l = {"level": level, "penalty": 0, "r": 1.0, "label": "", "reasons": []}
    items = [{"code": "x", "label": "x", "points": points - 50, "kind": "정황"}]
    return scoring.decide(l, decisive or [], original, items)


def test_verdict_boundaries():
    assert _decide(34)["verdict"] == "위험 의심"
    assert _decide(35)["verdict"] == "확인 필요"
    assert _decide(64)["verdict"] == "확인 필요"
    assert _decide(65)["verdict"] == "신뢰 가능"


def test_decisive_overrides():
    d = _decide(80, decisive=[{"code": "ai_mark", "label": "AI", "detail": ""}])
    assert d["verdict"] == "위험" and d["score"] <= 20
    o = _decide(40, original={"code": "c2pa_capture", "label": "서명", "detail": ""})
    assert o["verdict"] == "원본 확인" and o["score"] >= 90
    both = _decide(80, decisive=[{"code": "ai_mark", "label": "AI", "detail": ""}],
                   original={"code": "c2pa_capture", "label": "서명", "detail": ""})
    assert both["verdict"] == "위험"                              # 위험이 우선
