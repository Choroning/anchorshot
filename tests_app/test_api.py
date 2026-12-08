"""End-to-end API flow: link -> intake -> desk -> 원본 요청 -> 재제출 -> 공개 검증 -> 체인 무결성."""
import io

import piexif
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app import c2pa_svc


def jpeg(seed=0, exif=True, quality=93):
    import random
    from PIL import ImageDraw
    rnd = random.Random(seed)
    img = Image.new("RGB", (1600, 1200), (rnd.randrange(255), rnd.randrange(255), rnd.randrange(255)))
    d = ImageDraw.Draw(img)
    for _ in range(40):  # distinct scenes per seed so perceptual hashes differ
        x, y = rnd.randrange(1600), rnd.randrange(1200)
        d.rectangle([x, y, x + rnd.randrange(80, 600), y + rnd.randrange(80, 500)],
                    fill=(rnd.randrange(255), rnd.randrange(255), rnd.randrange(255)))
    kw = {"quality": quality}
    if exif:
        kw["exif"] = piexif.dump({
            "0th": {piexif.ImageIFD.Make: b"samsung", piexif.ImageIFD.Model: b"SM-S928N"},
            "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2026:11:01 09:10:00"}, "GPS": {}})
    b = io.BytesIO(); img.save(b, "JPEG", **kw); return b.getvalue()


def trusted_photo(seed):
    return c2pa_svc.sign(jpeg(seed, exif=False), "image/jpeg", signer="camera", title="Test camera image",
                         assertions=[], intent="create", generator="Test camera")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        assert c.post("/api/desk/login", json={"passcode": "21jo"}).status_code == 200
        r = c.post("/api/desk/links", json={"title": "테스트 사건", "slug": "test-event", "lat": 36.33,
                                            "lng": 127.42, "radius_km": 5})
        assert r.status_code == 200, r.text
        yield c


def test_desk_requires_login():
    with TestClient(app) as anon:
        assert anon.get("/api/desk/tips").status_code == 401


def test_upload_then_request_then_resubmit_live(client):
    r = client.post("/api/tips", data={"slug": "test-event", "description": "네거리에서 봤어요"},
                    files={"file": ("KakaoTalk_20261101_1.jpg", jpeg(1, exif=False, quality=80), "image/jpeg")})
    assert r.status_code == 200, r.text
    code, token = r.json()["code"], r.json()["receipt_token"]
    tip = client.get(f"/api/desk/tips/{code}").json()
    assert tip["verdict"] == "review"
    assert {c["key"]: c["status"] for c in tip["checks"]}["transit"] == "warn"
    assert tip["credential"] is False
    assert tip["integrity"]["ok"] is True

    act = client.post(f"/api/desk/tips/{code}/action", json={"action": "request"}).json()
    req_path = act["request_path"]
    rec = client.get(f"/api/receipt/{token}").json()
    assert rec["request"]["path"] == req_path

    nonce = client.post("/api/live/nonce").json()["nonce"]
    r2 = client.post("/api/tips", data={"method": "live", "nonce": nonce, "request_token": req_path.split("/")[-1],
                                        "lat": 36.331, "lng": 127.421},
                     files={"file": ("live.jpg", jpeg(2, exif=False), "image/jpeg")})
    assert r2.status_code == 200, r2.text
    new = client.get(f"/api/desk/tips/{r2.json()['code']}").json()
    assert new["verdict"] == "review"
    assert new["parent"]["code"] == code
    old = client.get(f"/api/desk/tips/{code}").json()
    assert old["status"] == "resolved" and old["child"]["code"] == new["code"]
    listed = [t["code"] for t in client.get("/api/desk/tips").json()["tips"]]
    assert new["code"] in listed and code not in listed


def test_live_nonce_cannot_be_reused(client):
    nonce = client.post("/api/live/nonce").json()["nonce"]
    ok = client.post("/api/tips", data={"method": "live", "nonce": nonce, "slug": "test-event"},
                     files={"file": ("a.jpg", jpeg(3, exif=False), "image/jpeg")})
    assert ok.status_code == 200
    again = client.post("/api/tips", data={"method": "live", "nonce": nonce, "slug": "test-event"},
                        files={"file": ("b.jpg", jpeg(4, exif=False), "image/jpeg")})
    assert again.status_code == 400


def test_request_disabled_for_verified_and_candidate_blocked_for_danger(client):
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("c.jpg", trusted_photo(5), "image/jpeg")}).json()["code"]
    r = client.post(f"/api/desk/tips/{code}/action", json={"action": "request"})
    assert r.status_code == 400  # v0 테스트에서 발견된 버그의 회귀 테스트
    # flag it -> registry; a re-upload of the same scene is now danger
    client.post(f"/api/desk/tips/{code}/action", json={"action": "flag", "message": "테스트 가짜"})
    code2 = client.post("/api/tips", data={"slug": "test-event"},
                        files={"file": ("again.jpg", jpeg(5, exif=False, quality=70), "image/jpeg")}).json()["code"]
    t2 = client.get(f"/api/desk/tips/{code2}").json()
    assert t2["verdict"] == "danger"
    assert client.post(f"/api/desk/tips/{code2}/action", json={"action": "candidate"}).status_code == 400


def test_publish_and_public_verify(client):
    data = jpeg(9)
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("p.jpg", data, "image/jpeg")}).json()["code"]
    assert client.post(f"/api/desk/tips/{code}/action", json={"action": "publish"}).status_code == 400  # not verified
    live = trusted_photo(11)
    code_live = client.post("/api/tips", data={"slug": "test-event"},
                            files={"file": ("l.jpg", live, "image/jpeg")}).json()["code"]
    pub = client.post(f"/api/desk/tips/{code_live}/action", json={"action": "publish"}).json()
    v = client.post("/api/verify", files={"file": ("x.jpg", live, "image/jpeg")}).json()
    assert v["match"] == "exact" and v["tip"]["published"] is True
    cert = client.get(f"/api/cert/{pub['public_id']}").json()
    assert cert["verdict"] == "verified"
    assert "원본 확인" in client.get(f"/badge/{pub['public_id']}.svg").text
    assert cert["integrity"]["ok"] is True
    # 앵커샷은 사본에 서명을 발급하지 않는다
    assert client.get(f"/files/{code_live}/credential.jpg").status_code == 404


def test_stored_original_tamper_is_detected(client):
    from app.config import FILES_DIR
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("t.jpg", jpeg(31), "image/jpeg")}).json()["code"]
    assert client.get(f"/api/desk/tips/{code}").json()["integrity"]["ok"] is True
    path = FILES_DIR / code / "original.jpg"
    original = path.read_bytes()
    try:
        path.write_bytes(jpeg(32))
        tip = client.get(f"/api/desk/tips/{code}").json()
        assert tip["integrity"]["ok"] is False and tip["integrity"]["file"] is False
        v = client.get("/api/ledger/verify").json()
        assert v["ok"] is False and v["files"]["mismatched"] >= 1
    finally:
        path.write_bytes(original)
    assert client.get("/api/ledger/verify").json()["ok"] is True


def test_ledger_chain_intact(client):
    v = client.get("/api/ledger/verify").json()
    assert v["ok"] and v["length"] >= 5


def test_openai_provenance_called_only_with_key(client, monkeypatch):
    from app import vendors
    calls = []

    class Resp:
        status_code = 200

        def json(self):
            return {"object": "content_provenance_check", "results": [
                {"type": "c2pa", "outcome": "not_detected", "validation_state": "not_present"},
                {"type": "synthid", "outcome": "detected", "model": "gpt-image"}]}

    def fake_post(url, **kw):
        calls.append((url, kw["files"]["file"][2]))
        return Resp()

    monkeypatch.setattr(vendors.httpx, "post", fake_post)
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("a.jpg", jpeg(41), "image/jpeg")}).json()["code"]
    assert calls == [] and client.get(f"/api/desk/tips/{code}").json()["verdict"] != "danger"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-only")
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("b.jpg", jpeg(42), "image/jpeg")}).json()["code"]
    assert calls == [(vendors.OPENAI_URL, "image/jpeg")]  # SynthID 확인은 가벼운 확인(접수 즉시)에 들어 있다
    tip = client.get(f"/api/desk/tips/{code}").json()
    assert tip["v3"]["depth"] == "light" and tip["v3"]["verdict"] == "위험"
    # 깊은 확인은 이미 받은 답을 다시 쓰고 OpenAI로 다시 보내지 않는다
    assert client.post(f"/api/desk/tips/{code}/action", json={"action": "deep"}).status_code == 200
    assert len(calls) == 1
    tip = client.get(f"/api/desk/tips/{code}").json()
    assert tip["verdict"] == "danger"
    assert {c["key"]: c["status"] for c in tip["checks"]}["ai_label"] == "fail"


def _live(client, token, data):
    nonce = client.post("/api/live/nonce").json()["nonce"]
    return client.post("/api/tips", data={"method": "live", "nonce": nonce, "request_token": token},
                       files={"file": ("live.jpg", data, "image/jpeg")})


def test_angle_request_needs_fresh_capture_and_flags_same_photo(client):
    first = jpeg(51, exif=False)
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("x.jpg", first, "image/jpeg")}).json()["code"]
    act = client.post(f"/api/desk/tips/{code}/action", json={"action": "request", "kind": "angle"}).json()
    token = act["request_path"].split("/")[-1]
    assert client.get(f"/api/requests/{token}").json()["kind"] == "angle"
    # 저장된 파일 업로드로는 응할 수 없다
    r = client.post("/api/tips", data={"request_token": token}, files={"file": ("y.jpg", first, "image/jpeg")})
    assert r.status_code == 400
    # 같은 사진을 라이브로 다시 보내면 중복 항목이 주의로 표시된다
    r = _live(client, token, first)
    assert r.status_code == 200, r.text
    dup = {c["key"]: c for c in client.get(f"/api/desk/tips/{r.json()['code']}").json()["checks"]}["duplicate"]
    assert dup["status"] == "warn" and "추가 촬영" in dup["title"]


def test_angle_request_with_new_photo_passes_duplicate(client):
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("x.jpg", jpeg(52, exif=False), "image/jpeg")}).json()["code"]
    token = client.post(f"/api/desk/tips/{code}/action",
                        json={"action": "request", "kind": "angle"}).json()["request_path"].split("/")[-1]
    r = _live(client, token, jpeg(53, exif=False))
    dup = {c["key"]: c for c in client.get(f"/api/desk/tips/{r.json()['code']}").json()["checks"]}["duplicate"]
    assert dup["status"] == "pass" and "새 사진" in dup["title"]


def test_trust_tier_is_labelled_and_official_list_loaded(client):
    from app import c2pa_svc
    assert c2pa_svc._anchors("official").count("BEGIN CERTIFICATE") >= 10
    assert c2pa_svc._anchors("interim").count("BEGIN CERTIFICATE") >= 10
    code = client.post("/api/tips", data={"slug": "test-event"},
                       files={"file": ("c.jpg", trusted_photo(54), "image/jpeg")}).json()["code"]
    tip = client.get(f"/api/desk/tips/{code}").json()
    assert tip["facts"]["c2pa"]["trust_tier"] == "demo"
    c2 = {c["key"]: c for c in tip["checks"]}["c2pa"]
    assert c2["status"] == "pass" and "시연용 데모 인증서" in c2["detail"]
