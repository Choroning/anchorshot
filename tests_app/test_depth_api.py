"""속보·정밀 기준과 가벼운·깊은 확인 흐름."""
import pytest
from fastapi.testclient import TestClient

from app import service
from app.main import app
from tests_app.test_api import jpeg, trusted_photo


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        assert c.post("/api/desk/login", json={"passcode": "21jo"}).status_code == 200
        for slug, std in (("fast-event", "속보"), ("main-event", "정밀")):
            r = c.post("/api/desk/links", json={"title": f"{std} 사건", "slug": slug, "standard": std})
            assert r.status_code == 200 and r.json()["standard"] == std
        yield c


def _tip(client, slug, seed, **kw):
    r = client.post("/api/tips", data={"slug": slug}, files={"file": (f"{seed}.jpg", jpeg(seed, **kw), "image/jpeg")})
    assert r.status_code == 200, r.text
    return client.get(f"/api/desk/tips/{r.json()['code']}").json()


def test_fast_verified_stays_light(client):
    r = client.post("/api/tips", data={"slug": "fast-event"}, files={"file": ("cam.jpg", trusted_photo(35), "image/jpeg")})
    t = client.get(f"/api/desk/tips/{r.json()['code']}").json()
    assert t["v3"]["verdict"] == "원본 확인"
    assert t["deep"]["state"] == "none" and t["v3"]["depth"] == "light" and t["v3"]["deep_pending"]


def test_bad_standard_rejected(client):
    assert client.post("/api/desk/links", json={"title": "x", "slug": "bad-std", "standard": "느림"}).status_code == 400


def test_precise_runs_deep_on_intake_and_blocks_without_evidence(client):
    t = _tip(client, "main-event", 31)
    assert t["standard"] == "정밀" and t["deep"]["state"] == "done"
    assert t["v3"]["depth"] == "deep"
    r = client.post(f"/api/desk/tips/{t['code']}/action", json={"action": "candidate"})
    assert r.status_code == 400  # 원본 요청·현장 추가 촬영 근거 없이 정밀 기준 보도 후보 불가


def test_fast_candidate_then_deep_downgrade_holds(client, monkeypatch):
    t = _tip(client, "fast-event", 32)
    # 속보 기준의 '확인 필요'는 접수 때 가벼운 확인만 하고, 보도 후보가 될 때 깊은 확인이 돈다
    assert t["standard"] == "속보" and t["v3"]["verdict"] == "확인 필요"
    assert t["deep"]["state"] == "none" and t["v3"]["depth"] == "light"
    # 깊은 확인에서 AI 생성 탐지가 나왔다고 가정한다
    real = service._v3_analyze

    def fake(*a, **k):
        out = real(*a, **k)
        if k.get("depth") == "deep":
            out.update(verdict="위험 의심", score=20)
        return out
    monkeypatch.setattr(service, "_v3_analyze", fake)
    r = client.post(f"/api/desk/tips/{t['code']}/action", json={"action": "candidate"})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/desk/tips/{t['code']}").json()
    assert after["deep"]["state"] == "done" and after["deep"]["after"] == "위험 의심"
    assert after["status"] == "hold" and after["deep"].get("correction") is True
    assert any(a["action"] == "deep" and "정정" in a["note"] for a in after["audit"])


def test_suspect_cannot_be_candidate(client, monkeypatch):
    t = _tip(client, "fast-event", 33)
    service.db.ex("UPDATE tips SET context=json_set(context, '$.v3.verdict', '위험 의심') WHERE code=?", (t["code"],))
    assert client.post(f"/api/desk/tips/{t['code']}/action", json={"action": "candidate"}).status_code == 400


def test_manual_deep_button(client):
    t = _tip(client, "fast-event", 34)
    assert t["deep"]["state"] == "none"
    assert client.post(f"/api/desk/tips/{t['code']}/action", json={"action": "deep"}).status_code == 200
    again = client.post(f"/api/desk/tips/{t['code']}/action", json={"action": "deep"})
    assert again.status_code == 400
    assert client.get(f"/api/desk/tips/{t['code']}").json()["deep"]["state"] == "done"


def test_deep_reports_each_provider(client):
    t = _tip(client, "main-event", 36)
    d = t["deep"]
    # 키가 없는 환경: 깊은 확인은 끝났지만 외부 확인 4개는 실행하지 못했다고 따로 보인다
    assert d["state"] == "done" and len(d["providers"]) == 4
    assert d["missed"] == list(d["providers"]) and all(not p["ok"] and p["reason"] for p in d["providers"].values())
    assert any(a["action"] == "deep" and "실행 못 한 확인 4개" in a["note"] for a in t["audit"])
    row = next(x for x in client.get("/api/desk/tips").json()["tips"] if x["code"] == t["code"])
    assert row["deep_missed"] == 4


def test_precise_badge_needs_deep(client):
    r = client.post("/api/tips", data={"slug": "main-event"}, files={"file": ("cam.jpg", trusted_photo(37), "image/jpeg")})
    code = r.json()["code"]
    assert client.get(f"/api/desk/tips/{code}").json()["v3"]["verdict"] == "원본 확인"
    service.db.ex("UPDATE tips SET context=json_set(context, '$.deep.state', 'none') WHERE code=?", (code,))
    blocked = client.post(f"/api/desk/tips/{code}/action", json={"action": "publish"})
    assert blocked.status_code == 400 and "깊은 확인" in blocked.json()["error"]   # 배지도 후보 지정과 같은 기준
    service.db.ex("UPDATE tips SET context=json_set(context, '$.deep.state', 'done') WHERE code=?", (code,))
    assert client.post(f"/api/desk/tips/{code}/action", json={"action": "publish"}).status_code == 200
