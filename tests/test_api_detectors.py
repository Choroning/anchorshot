"""AI 생성·얼굴 합성 탐지 API와 역검색 부분 일치. 외부 호출은 모의 객체로 바꾼다."""
from __future__ import annotations

import base64
import io

import httpx

import piexif
from PIL import Image, PngImagePlugin

from anchorshot3 import detectors, reverse_search
from anchorshot3.facts import strip_metadata
from conftest import camera_exif, jpeg, scene


def _gps_jpeg() -> bytes:
    d = piexif.load(camera_exif())
    d["GPS"] = {piexif.GPSIFD.GPSLatitudeRef: b"N", piexif.GPSIFD.GPSLatitude: ((37, 1), (35, 1), (0, 1))}
    return jpeg(scene(7, 400, 300), exif=piexif.dump(d))


class _Resp:
    def __init__(self, payload):
        self._p = payload

    def json(self):
        return self._p


def test_sightengine_scores(monkeypatch):
    monkeypatch.setenv("SIGHTENGINE_API_USER", "u")
    monkeypatch.setenv("SIGHTENGINE_API_SECRET", "s")
    sent = {}

    def post(url, files=None, data=None, **kw):
        sent.update(data, media=files["media"][1])
        return _Resp({"status": "success", "type": {"ai_generated": 0.97, "deepfake": 0.6,
                                                    "ai_generators": {"firefly": 0.9, "flux": 0.01}}})
    monkeypatch.setattr(httpx, "post", post)
    se = detectors.sightengine(_gps_jpeg(), "a.jpg")
    assert sent["models"] == "genai,deepfake" and se["generators"] == {"firefly": 0.9}
    assert b"Exif" not in sent["media"] and b"samsung" not in sent["media"]   # 제보자 GPS·기기 기록은 보내지 않는다
    items = {i["code"]: i for i in detectors.evaluate(se, 1.0)}
    assert items["ai_detector"]["points"] == -25 and items["deepfake"]["points"] == -10
    assert detectors.evaluate(se, 0.3)[0]["points"] == -7.5   # 손실이 크면 영향이 줄어든다


def test_sightengine_without_key(monkeypatch):
    monkeypatch.delenv("SIGHTENGINE_API_USER", raising=False)
    assert detectors.sightengine(b"x")["checked"] is False and detectors.evaluate({"checked": False}, 1.0) == []


def test_partial_match_is_donor_candidate():
    res = {"checked": True, "pages": [{"url": "https://a.example/zoo", "full": False, "partial": True},
                                      {"url": "https://b.example/same", "full": True, "partial": False}]}
    _, items = reverse_search.evaluate(res, None, False)
    codes = {i["code"]: i for i in items}
    assert "a.example/zoo" in codes["web_partial"]["detail"] and "b.example" not in codes["web_partial"]["detail"]


def test_strip_metadata_keeps_pixels_drops_gps():
    raw = _gps_jpeg()
    clean, mime = strip_metadata(raw)
    assert mime == "image/jpeg" and b"Exif" not in clean and len(clean) < len(raw)
    assert Image.open(io.BytesIO(clean)).tobytes() == Image.open(io.BytesIO(raw)).tobytes()
    png = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "GPS 37.58")
    scene(7, 400, 300).save(png, "PNG", pnginfo=info)
    out, mime = strip_metadata(png.getvalue())
    assert mime == "image/png" and b"GPS 37.58" not in out and Image.open(io.BytesIO(out)).size == scene(7, 400, 300).size
    assert strip_metadata(b"not an image") is None


def test_vision_sends_stripped(monkeypatch):
    monkeypatch.setenv("GOOGLE_VISION_API_KEY", "k")
    sent = {}

    class C:
        def post(self, url, params=None, json=None):
            sent["b"] = base64.b64decode(json["requests"][0]["image"]["content"])
            return type("R", (), {"status_code": 200, "json": lambda self: {"responses": [{"webDetection": {}}]}})()
    assert reverse_search.web_detection(_gps_jpeg(), C())["checked"] is True
    assert b"Exif" not in sent["b"]
