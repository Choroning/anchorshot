"""가벼운 확인은 외부 API를 부르지 않고, 깊은 확인만 부른다."""
from __future__ import annotations

import io

from PIL import Image

from anchorshot3 import detectors, pipeline, provenance, reverse_search


def _jpg() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 90, 60)).save(b, "JPEG", quality=90)
    return b.getvalue()


def _spy(monkeypatch) -> list[str]:
    called: list[str] = []
    monkeypatch.setattr(detectors, "sightengine", lambda *a, **k: called.append("sightengine") or {"checked": False})
    monkeypatch.setattr(reverse_search, "search", lambda *a, **k: called.append("reverse") or {"checked": False})
    monkeypatch.setattr(provenance, "read_openai", lambda *a, **k: called.append("openai")
                        or {"checked": False, "reason": "OPENAI_API_KEY 없음"})
    monkeypatch.setattr(provenance, "recover_manifest", lambda *a, **k: called.append("recover") or {"checked": False})
    return called


def test_light_calls_only_openai_provenance(monkeypatch):
    # 가벼운 확인의 외부 호출은 무료·동기 응답인 OpenAI 출처 확인(SynthID·C2PA) 하나뿐
    called = _spy(monkeypatch)
    r = pipeline.analyze(_jpg(), filename="a.jpg", write_ledger=False, depth="light")
    assert called == ["openai"]
    assert r["depth"] == "light" and r["deep_pending"] == pipeline.DEEP_STEPS
    assert r["detectors"]["sightengine"]["reason"] == "깊은 확인에서 확인"
    assert r["scene"]["available"] in (True, False)  # 태양 계산은 로컬이라 가벼운 확인에도 있다


def test_light_synthid_is_decisive_and_retry_on_timeout(monkeypatch):
    _spy(monkeypatch)
    hit = {"checked": True, "c2pa": None, "synthid": {"outcome": "detected"}}
    r = pipeline.analyze(_jpg(), filename="a.jpg", write_ledger=False, depth="light", openai_result=hit)
    assert r["decision"]["verdict"] == "위험"  # 가벼운 확인만으로 바로 위험
    slow = pipeline.analyze(_jpg(), filename="a.jpg", write_ledger=False, depth="light",
                            openai_result={"checked": False, "reason": "ReadTimeout"})
    assert "OpenAI 출처 확인 다시 시도" in slow["deep_pending"]


def test_deep_calls_external_steps(monkeypatch):
    called = _spy(monkeypatch)
    r = pipeline.analyze(_jpg(), filename="a.jpg", write_ledger=False, depth="deep", use_weather=False)
    assert set(called) == {"sightengine", "reverse", "openai", "recover"}
    assert r["depth"] == "deep" and r["deep_pending"] == []


def test_light_keeps_decisive_local_marks(monkeypatch):
    # 가짜를 확정하는 로컬 근거(PNG 생성 도구 기록)는 가벼운 확인에서도 바로 위험
    _spy(monkeypatch)
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_text("parameters", "a wolf on the road, Steps: 30")
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 10, 10)).save(b, "PNG", pnginfo=info)
    r = pipeline.analyze(b.getvalue(), filename="a.png", write_ledger=False, depth="light")
    assert r["decision"]["verdict"] == "위험"
