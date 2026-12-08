"""Unit tests for the deterministic checklist (app/engine/checks.py)."""
from datetime import datetime, timedelta, timezone

from app.engine import checks as C

KST = timezone(timedelta(hours=9))
RECEIVED = datetime(2026, 4, 10, 11, 0, tzinfo=KST)
EVENT = {"lat": 36.2896, "lng": 127.3974, "radius_km": 5, "started_at": datetime(2026, 4, 10, 9, 30, tzinfo=KST)}


def facts(**kw):
    base = {
        "filename": "20260410_104107.jpg", "format": "JPEG", "width": 4000, "height": 3000,
        "make": "samsung", "model": "SM-S928N", "software": "S928NKSU2AXB1",
        "taken_at": "2026-04-10T10:41:07+09:00", "modified_at": "2026-04-10T10:41:07+09:00",
        "gps": {"lat": 36.2920, "lng": 127.4010}, "jpeg_quality": 95,
        "png_text": {}, "xmp": {}, "c2pa": {"present": False},
    }
    base.update(kw)
    return base


def ctx(**kw):
    base = {"received_at": RECEIVED, "event": EVENT, "duplicates": [],
            "ledger": {"seq": 7, "entry_hash": "ab" * 32, "ots": "submitted"}}
    base.update(kw)
    return base


def by_key(results):
    return {r["key"]: r for r in results}


def test_camera_original_without_signature_needs_review():
    r = C.run_checks(facts(), ctx())
    k = by_key(r)
    assert k["c2pa"]["status"] == C.NONE
    assert k["camera_meta"]["status"] == C.PASS
    assert k["capture_time"]["status"] == C.PASS
    assert k["location"]["status"] == C.PASS
    assert C.verdict(r) == "review"  # metadata alone never yields 원본 확인


def test_trusted_device_signature_is_verified():
    m = {"present": True, "state": "Trusted", "signer": "Demo Phone Camera", "capture": True,
         "ai_generated": False, "edit_actions": [], "failures": []}
    r = C.run_checks(facts(c2pa=m), ctx())
    assert by_key(r)["c2pa"]["status"] == C.PASS
    assert C.verdict(r) == "verified"


def test_tampered_signature_is_danger():
    m = {"present": True, "state": "Invalid", "failures": ["assertion.dataHash.mismatch"]}
    r = C.run_checks(facts(c2pa=m), ctx())
    assert by_key(r)["c2pa"]["status"] == C.FAIL
    assert C.verdict(r) == "danger"


def test_untrusted_signer_is_warning_not_pass():
    m = {"present": True, "state": "Valid", "signer": "Unverified Editor", "ai_generated": False}
    assert C.check_c2pa(facts(c2pa=m), ctx()).status == C.WARN


def test_ai_generated_c2pa_is_danger_even_if_signature_trusted():
    m = {"present": True, "state": "Trusted", "signer": "Demo AI Image Generator", "ai_generated": True,
         "generator": "Demo AI Image Generator 1.0", "edit_actions": []}
    r = by_key(C.run_checks(facts(c2pa=m, make=None, model=None, taken_at=None), ctx()))
    assert r["ai_label"]["status"] == C.FAIL
    assert r["c2pa"]["status"] == C.WARN
    assert C.verdict(list(r.values())) == "danger"


def test_ai_tool_in_png_parameters():
    f = facts(format="PNG", make=None, model=None, taken_at=None, gps=None,
              png_text={"parameters": "a wolf on a crosswalk\nSteps: 30, Sampler: Euler a"})
    assert C.check_ai_label(f, ctx()).status == C.FAIL


def test_iptc_digital_source_type_in_xmp():
    f = facts(xmp={"present": True, "digital_source_type": "trainedAlgorithmicMedia"})
    assert C.check_ai_label(f, ctx()).status == C.FAIL


def test_kakaotalk_forward_detected():
    f = facts(filename="KakaoTalk_20260410_105512345.jpg", make=None, model=None, software=None,
              taken_at=None, modified_at=None, gps=None, width=1280, height=960, jpeg_quality=80)
    t = C.check_transit(f, ctx())
    assert t.status == C.WARN
    assert "카카오톡" in t.detail and "1280" in t.detail and "80" in t.detail
    assert C.check_camera_meta(f, ctx()).status == C.WARN


def test_screenshot_png_detected():
    f = facts(filename="image.png", format="PNG", make=None, model=None, taken_at=None,
              width=1080, height=2340, jpeg_quality=None, gps=None)
    assert C.check_transit(f, ctx()).status == C.WARN


def test_photo_taken_before_event_is_danger():
    f = facts(taken_at="2024-05-02T15:20:00+09:00", modified_at="2024-05-02T15:20:00+09:00")
    r = C.check_capture_time(f, ctx())
    assert r.status == C.FAIL and "사건 발생" in r.title


def test_future_timestamp_is_danger():
    f = facts(taken_at="2026-04-10T13:00:00+09:00")
    assert C.check_capture_time(f, ctx()).status == C.FAIL


def test_old_photo_without_event_is_warning():
    f = facts(taken_at="2026-03-01T10:00:00+09:00")
    assert C.check_capture_time(f, ctx(event=None)).status == C.WARN


def test_far_location_is_danger():
    f = facts(gps={"lat": 37.5663, "lng": 126.9019})  # 서울 마포구
    r = C.check_location(f, ctx())
    assert r.status == C.FAIL and "서울 마포구" in r.detail


def test_location_just_outside_radius_is_warning():
    f = facts(gps={"lat": 36.3554, "lng": 127.3838})  # ~7km
    assert C.check_location(f, ctx()).status == C.WARN


def test_no_gps_is_none():
    assert C.check_location(facts(gps=None), ctx()).status == C.NONE


def test_editor_software_and_resave_flagged():
    f = facts(software="Adobe Photoshop 26.0 (Windows)", modified_at="2026-04-10T13:41:07+09:00")
    r = C.check_edits(f, ctx())
    assert r.status == C.WARN and "Photoshop" in r.detail and "3시간" in r.detail


def test_phone_firmware_software_is_not_an_edit():
    assert C.check_edits(facts(), ctx()).status == C.PASS


def test_known_fake_match_is_danger():
    dup = [{"kind": "known_fake", "distance": 4, "label": "대전 늑대 AI 합성(2026-04-10)", "ref": "KF-1"}]
    r = C.run_checks(facts(), ctx(duplicates=dup))
    assert by_key(r)["duplicate"]["status"] == C.FAIL
    assert C.verdict(r) == "danger"


def test_same_scene_from_other_reporter_is_warning():
    dup = [{"kind": "tip", "distance": 6, "label": "#T-0003", "ref": "T-0003"}]
    assert C.check_duplicate(facts(), ctx(duplicates=dup)).status == C.WARN


def test_browser_capture_alone_still_needs_review():
    live = {"captured_at": RECEIVED - timedelta(seconds=3), "device": "Android · Chrome"}
    dev = {"lat": 36.2905, "lng": 127.3990, "accuracy": 12}
    f = facts(make=None, model=None, software=None, taken_at=None, modified_at=None, gps=None,
              filename="live.jpg", width=1920, height=1440, jpeg_quality=92)
    r = C.run_checks(f, ctx(live=live, device_location=dev, event={**EVENT, "started_at": RECEIVED - timedelta(minutes=40)}))
    k = by_key(r)
    assert k["c2pa"]["status"] == C.WARN and "3초" in k["c2pa"]["detail"]
    assert k["location"]["status"] == C.PASS
    assert C.verdict(r) == "review"


def test_live_capture_with_long_delay_is_not_verified():
    live = {"captured_at": RECEIVED - timedelta(minutes=10)}
    assert C.check_c2pa(facts(), ctx(live=live)).status == C.WARN


def test_ledger_states():
    assert C.check_ledger(facts(), ctx(ledger={"seq": 1, "entry_hash": "0" * 64, "ots": "disabled"})).status == C.NONE
    assert C.check_ledger(facts(), ctx(ledger=None)).status == C.WARN
    assert C.check_ledger(facts(), ctx(ledger={"seq": 1, "entry_hash": "0" * 64, "ots": "failed"})).status == C.WARN
    assert C.check_ledger(facts(), ctx()).status == C.PASS


def test_every_result_has_all_nine_keys_in_order():
    r = C.run_checks(facts(), ctx())
    assert [x["key"] for x in r] == C.ORDER
    assert all(x["status"] in (C.PASS, C.WARN, C.FAIL, C.NONE) for x in r)


def test_open_watermark_found_is_danger():
    f = facts(format="PNG", make=None, model=None, taken_at=None, gps=None,
              watermark={"checked": True, "found": "Stable Diffusion XL 기본 워터마크", "match": "48/48"})
    r = C.check_ai_label(f, ctx())
    assert r.status == C.FAIL and "Stable Diffusion XL" in r.detail


def test_openai_synthid_detected_is_danger():
    oa = {"checked": True, "c2pa": {"outcome": "not_detected", "validation_state": "not_present"},
          "synthid": {"outcome": "detected", "model": "gpt-image"}}
    k = by_key(C.run_checks(facts(vendor={"openai": oa}), ctx()))
    assert k["ai_label"]["status"] == C.FAIL and "SynthID" in k["ai_label"]["detail"]
    assert C.verdict(C.run_checks(facts(vendor={"openai": oa}), ctx())) == "danger"


def test_openai_not_detected_is_not_evidence_of_real():
    oa = {"checked": True, "c2pa": {"outcome": "not_detected"}, "synthid": {"outcome": "not_detected"}}
    k = by_key(C.run_checks(facts(vendor={"openai": oa}), ctx()))
    assert k["ai_label"]["status"] == C.PASS and "OpenAI 출처 API" in k["ai_label"]["detail"]
    assert C.verdict(C.run_checks(facts(vendor={"openai": oa}), ctx())) == "review"


def test_trustmark_without_manifest_warns_but_does_not_verify():
    r = C.run_checks(facts(trustmark={"checked": True, "found": True, "schema": 1, "id": "abc"}), ctx())
    assert by_key(r)["c2pa"]["status"] == C.WARN and "TrustMark" in by_key(r)["c2pa"]["title"]
    assert C.verdict(r) == "review"
