"""판정 파이프라인 S0–S5를 한 번에 돌린다."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import archive as arch
from . import detectors, device, facts as factmod, ledger, loss as lossmod, metadata_checks, provenance, reverse_search, scene
from .scoring import danger_from_provenance, decide, original_confirmed

VIA = {"kakao": "카카오톡", "email": "메일", "link": "제보 링크", "upload": "데스크 직접 업로드", "web": "인터넷에서 가져옴"}
# 가벼운 확인에서 빼는 단계: 사진을 외부 API로 보내 시간과 건당 비용이 드는 것.
# OpenAI 출처 확인(SynthID·C2PA)은 무료·동기 응답의 결정 근거라 호출한 쪽이 결과를 넘기면 가벼운 확인에서 쓴다
DEEP_STEPS = ["역이미지 검색", "Sightengine AI 생성·얼굴 합성 탐지", "지워진 C2PA 기록 되찾기(Adobe)", "현장 날씨"]
_NO_KEY = ("없음", "끔", "지원하지 않는")


def analyze(data: bytes, *, filename: str = "", received_at: datetime | None = None, received_via: str = "upload",
            event_time: datetime | None = None, event_id: str | None = None, reporter: str | None = None,
            source_url: str | None = None, archive_root: str | Path | None = None, add_to_archive: bool = True,
            use_reverse: bool = True, write_ledger: bool = True, openai_result: dict | None = None,
            uploader_device: str | None = None, parent_device: dict | None = None,
            scene_location: dict | None = None, scene_time: datetime | None = None,
            use_weather: bool = True, depth: str = "deep") -> dict[str, Any]:
    """depth="light": 로컬 근거만(외부 호출 0). depth="deep": 외부 API 단계까지."""
    if depth not in ("light", "deep"):
        raise ValueError("depth는 light 또는 deep")
    deep = depth == "deep"
    use_reverse, use_weather = use_reverse and deep, use_weather and deep
    received_at = received_at or datetime.now(timezone.utc)
    f = factmod.extract(data, filename)
    _, img = factmod.load_image(data)

    # S0 접수 기록(웹 앱은 자체 해시 체인·OpenTimestamps가 있어 write_ledger=False로 부른다)
    rec = None
    if archive_root and write_ledger:
        rec = ledger.append(Path(archive_root) / "ledger.jsonl", {
            "sha256": f["sha256"], "received_at": received_at.isoformat(), "via": received_via,
            "event_id": event_id, "reporter": reporter, "source_url": source_url})

    # S1 손실
    loss = lossmod.diagnose(f).as_dict()

    # S2 결정 근거: 출처 표시
    prov = provenance.analyze(data, img, f, openai=openai_result, external=deep)
    decisive = danger_from_provenance(prov)
    original = original_confirmed(prov)
    items: list[dict] = []
    if prov["trustmark"].get("found"):
        items.append({"code": "trustmark", "label": "TrustMark: 한때 Content Credentials가 붙어 있던 파일",
                      "points": 0, "kind": "참고", "detail": f"식별자 {prov['trustmark'].get('id')}"})
    rc = prov.get("recovered") or {}
    if rc.get("readable") and rc.get("captured_original") and not (rc.get("ai_generated") or rc.get("ai_inference")):
        items.append({"code": "recovered_capture", "label": "지워진 C2PA 기록을 되찾음: 카메라 촬영 기록",
                      "points": 10, "kind": "보강",
                      "detail": f"서명자 {rc.get('signer')}. 지금 파일은 원본이 아니라서 원본 확인이 아닌 보강으로만 씁니다."})

    # S2 결정 근거: 보관소와 역검색
    matches: list = []
    if archive_root:
        a = arch.Archive(archive_root)
        try:
            matches = a.search(data, img, f["sha256"])
            d2, i2 = arch.evaluate(matches, event_id=event_id, event_time=event_time)
            decisive += d2
            items += i2
            if add_to_archive:
                a.add(data, kind="external" if received_via == "web" else "report",
                      first_seen=received_at.isoformat(), event_id=event_id, reporter=reporter,
                      source=source_url or VIA.get(received_via, received_via), sha256=f["sha256"])
        finally:
            a.close()
    web = reverse_search.search(data) if use_reverse else \
        {"checked": False, "reason": "끔" if deep else "깊은 확인에서 확인"}
    d3, i3 = reverse_search.evaluate(web, event_time, received_via == "web")
    decisive += d3
    items += i3

    # S3 메타데이터와 학습형 탐지기
    items += metadata_checks.check(f, loss, prov, received_at, event_time)
    dev_items, dev_info = device.check(f, uploader_device, parent_device)
    items += dev_items
    se = detectors.sightengine(data, Path(filename).name if filename else "", f["mime"]) if deep else \
        {"checked": False, "reason": "깊은 확인에서 확인"}
    items += detectors.evaluate(se, loss["r"])

    decision = decide(loss, decisive, original, items)

    # 현장 정보는 점수에 넣지 않는다. 장소는 사진 GPS > 호출자가 준 위치(제보 기기·사건 링크) 순
    loc = {"lat": f["gps_coords"][0], "lng": f["gps_coords"][1], "source": "사진 GPS 기록"} if f.get("gps_coords") \
        else scene_location
    taken = datetime.fromisoformat(f["taken_at"]) if f.get("taken_at") else None
    when, basis = ((scene_time, "촬영 시각(현장 촬영)") if scene_time else (taken, "사진 촬영 기록") if taken
                   else (event_time, "사건 시각") if event_time else (received_at, "받은 시각"))
    scene_out = scene.info(when, basis, loc, use_weather=use_weather)

    pending: list[str] = [] if deep else list(DEEP_STEPS)
    oa = prov["openai"]
    if not deep and not oa.get("checked") and not any(w in str(oa.get("reason", "")) for w in _NO_KEY):
        pending.append("OpenAI 출처 확인 다시 시도")  # 시간 초과·한도 초과 등
    return {
        "depth": depth,
        "deep_pending": pending,
        "file": {k: f[k] for k in ("filename", "sha256", "format", "width", "height", "make", "model",
                                    "taken_at", "jpeg_quality", "software")},
        "context": {"received_at": received_at.isoformat(), "received_via": VIA.get(received_via, received_via),
                    "event_time": event_time.isoformat() if event_time else None, "event_id": event_id,
                    "reporter": reporter, "source_url": source_url},
        "ledger": rec,
        "loss": loss,
        "provenance": {
            "c2pa": {k: prov["c2pa"].get(k) for k in ("present", "state", "trust_tier", "signer", "source_types",
                                                       "captured_original", "ai_inference", "edit_actions", "failures")},
            "ai_marks": prov["ai_marks"],
            "checked": {"open_watermark": prov["open_watermark"].get("checked", False),
                        "trustmark": prov["trustmark"].get("checked", False),
                        "openai": prov["openai"].get("checked", False),
                        "recovered": prov["recovered"].get("checked", False)},
            "recovered": {k: v for k, v in prov["recovered"].items() if k != "secret"},
            "not_checked_reasons": {k: prov[k].get("reason") for k in ("open_watermark", "trustmark", "openai", "recovered")
                                    if not prov[k].get("checked")},
        },
        "archive_matches": [m.__dict__ for m in matches],
        "reverse_search": {k: web.get(k) for k in ("checked", "reason", "full_matches", "earliest")},
        "detectors": {"sightengine": se},
        "device": dev_info,
        "scene": scene_out,
        "decision": decision,
    }
