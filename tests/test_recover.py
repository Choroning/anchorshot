"""지워진 C2PA 기록 되찾기(soft binding 조회). 외부 호출은 모의 객체로 바꾼다."""
from __future__ import annotations

import json

import httpx

from anchorshot3 import pipeline, provenance
from conftest import jpeg, scene

FIREFLY = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
CAMERA = "http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture"


class _Resp:
    def __init__(self, payload=None, content=b""):
        self._p, self.content, self.status_code = payload, content, 200

    def json(self):
        return self._p

    def raise_for_status(self):
        pass


class _Reader:
    store: dict = {}

    def __init__(self, *a, **kw):
        assert kw.get("manifest_data") == b"STORE"

    def json(self):
        return json.dumps(self.store)

    def close(self):
        pass


def _mock(monkeypatch, source_type, calls):
    def post(url, params=None, **kw):
        calls.append(params)
        return _Resp({"matches": [{"manifestId": "urn-c2pa-x", "endpoint": "https://cai-manifests.adobe.com/"}]})
    monkeypatch.setenv("CAI_SOFTBINDING_API_KEY", "test")
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: _Resp(content=b"STORE"))
    _Reader.store = {"active_manifest": "m", "manifests": {"m": {
        "signature_info": {"common_name": "Adobe Inc."},
        "assertions": [{"label": "c2pa.actions.v2", "data": {"actions": [
            {"action": "c2pa.created", "digitalSourceType": source_type}]}}]}}}
    monkeypatch.setattr(provenance.c2pa, "Reader", _Reader)


def test_recovered_ai_is_danger(monkeypatch, received):
    calls = []
    _mock(monkeypatch, FIREFLY, calls)
    r = pipeline.analyze(jpeg(scene(7), 85), received_at=received, use_reverse=False, use_weather=False)
    assert r["decision"]["verdict"] == "위험"
    assert any("되찾음" in m for m in r["provenance"]["ai_marks"])
    assert calls and calls[0]["alg"] == provenance.SB_FINGERPRINT_ALG


def test_recovered_capture_is_support(monkeypatch, received):
    _mock(monkeypatch, CAMERA, [])
    r = pipeline.analyze(jpeg(scene(8), 85), received_at=received, use_reverse=False, use_weather=False)
    codes = [l["code"] for l in r["decision"]["lines"]]
    assert "recovered_capture" in codes and r["decision"]["verdict"] != "원본 확인"


def test_watermark_hint_sent(monkeypatch):
    calls = []
    _mock(monkeypatch, CAMERA, calls)
    provenance.recover_manifest(jpeg(scene(7, 400, 300)), "image/jpeg", {"found": True, "variant": "P", "secret": "0101"})
    assert calls[0]["hintAlg"] == provenance.SB_WATERMARK_ALG and calls[0]["hintValue"]


def test_no_key_no_call(monkeypatch):
    monkeypatch.delenv("CAI_SOFTBINDING_API_KEY", raising=False)
    assert provenance.recover_manifest(b"x", "image/jpeg", {})["checked"] is False
