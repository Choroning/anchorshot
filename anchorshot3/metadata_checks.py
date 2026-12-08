"""S3 메타데이터 정합성: 파일이 스스로 주장하는 내용끼리, 또는 받은 시각·사건 시각과 맞는지 본다."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

EDITOR_PATTERNS = [
    ("ExifTool", r"exiftool"), ("Photoshop", r"photoshop"), ("Lightroom", r"lightroom"), ("GIMP", r"\bgimp\b"),
    ("Snapseed", r"snapseed"), ("PicsArt", r"picsart"), ("Meitu", r"meitu"), ("Canva", r"canva"),
    ("Affinity", r"affinity"), ("Pixelmator", r"pixelmator"), ("piexif", r"piexif"),
]
TIME_TOLERANCE = timedelta(minutes=10)
BEFORE_EVENT = timedelta(hours=24)
THUMB_MISMATCH = 18          # pHash 64비트 중 다른 비트 수
PROFILE_QUALITY_MIN = 80     # 카메라 기록이 있는데 이보다 낮으면 기종과 압축 설정이 맞지 않는다고 본다


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def item(code: str, label: str, points: float, kind: str, detail: str = "") -> dict[str, Any]:
    return {"code": code, "label": label, "points": points, "kind": kind, "detail": detail}


def editor_traces(facts: dict[str, Any]) -> list[str]:
    xmp = facts.get("xmp") or {}
    hay = " | ".join(str(x) for x in (facts.get("software"), xmp.get("toolkit"), xmp.get("creator_tool"),
                                       " ".join(xmp.get("history_agents") or [])) if x)
    return [name for name, pat in EDITOR_PATTERNS if re.search(pat, hay, re.I)]


def check(facts: dict[str, Any], loss: dict[str, Any], prov: dict[str, Any],
          received_at: datetime, event_time: datetime | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    taken = _dt(facts.get("taken_at"))
    if taken:
        if taken > received_at + TIME_TOLERANCE:
            out.append(item("time_after_receipt", "촬영 시각이 받은 시각보다 늦음", -20, "정황",
                            f"파일 촬영 시각 {taken.isoformat()} / 받은 시각 {received_at.isoformat()}"))
        if event_time and taken < event_time - BEFORE_EVENT:
            out.append(item("taken_before_event", "촬영 기록이 사건보다 하루 이상 이름", -20, "정황",
                            f"파일 촬영 시각 {taken.isoformat()} / 사건 시각 {event_time.isoformat()}"))

    fmt, make, q = facts.get("format"), facts.get("make"), facts.get("jpeg_quality")
    if make and fmt in ("PNG", "WEBP"):
        out.append(item("profile_format", "기종 정보와 파일 형식이 맞지 않음", -15, "정황",
                        f"{make} 기종 기록이 있지만 휴대폰 카메라가 만들지 않는 {fmt} 파일입니다."))
    elif make and q is not None and q < PROFILE_QUALITY_MIN:
        out.append(item("profile_quality", "기종 정보와 압축 설정이 맞지 않음", -15, "정황",
                        f"{make} 기종 기록이 있지만 JPEG 품질이 약 {q}로 카메라 원본 설정과 다릅니다."))

    th = facts.get("thumbnail") or {}
    if th.get("checked") and th.get("distance", 0) > THUMB_MISMATCH:
        out.append(item("thumb_mismatch", "내장 미리보기가 본 사진과 다른 장면", -15, "정황",
                        f"pHash 거리 {th['distance']}/64"))

    eds = editor_traces(facts)
    if eds:
        out.append(item("editor_trace", "편집 프로그램 흔적", -10, "정황", ", ".join(eds)))

    c = prov.get("c2pa") or {}
    if c.get("present") and not c.get("ai_generated"):
        if c.get("state") != "Trusted":
            out.append(item("c2pa_untrusted", "C2PA 서명을 신뢰할 수 없음(신뢰 목록 밖·인증서 만료 등)", -5, "정황",
                            f"검증 상태 {c.get('state')}, {', '.join(x for x in c.get('failures') or [] if x)}"))
        elif not c.get("captured_original") and c.get("edit_actions"):
            out.append(item("c2pa_edited", "촬영 뒤 편집된 C2PA 기록", -5, "정황", ", ".join(c["edit_actions"])))

    no_profile_issue = not any(i["code"].startswith("profile") or i["code"] == "thumb_mismatch" for i in out)
    if loss.get("level") == "L0" and th.get("checked") and no_profile_issue and not eds:
        out.append(item("camera_original", "카메라 원본 특징 일치", +10, "보강",
                        "카메라 기록, 원본 수준 압축, 내장 미리보기 일치"))
    return out
