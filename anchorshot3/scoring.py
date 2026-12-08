"""S5 점수와 판정. 가감점·경계값은 시험 세트로 맞추기 전의 초기값이다(docs/DESIGN.md 2-4, 2-5)."""
from __future__ import annotations

from typing import Any

BASE = 50
DANGER_CAP = 20
ORIGINAL_FLOOR = 90
SUSPECT_MAX = 34
CHECK_MAX = 64

NEXT_ACTIONS = {
    "위험": ["보도 보류", "가짜 목록 등록"],
    "원본 확인": ["보도 후보 지정", "확인 배지 발급"],
    "위험 의심": ["두 사람이 함께 확인", "원본 파일 요청"],
    "확인 필요": ["원본 파일 요청", "현장 추가 촬영 요청"],
    "신뢰 가능": ["보도 후보 지정(원본 미확인 표시)"],
}


def original_confirmed(prov: dict[str, Any]) -> dict | None:
    c = prov.get("c2pa") or {}
    if c.get("present") and c.get("state") == "Trusted" and c.get("captured_original") \
            and not c.get("ai_generated") and not c.get("failures"):
        return {"code": "c2pa_capture", "label": "유효한 C2PA 촬영 서명",
                "detail": f"서명자 {c.get('signer')}, 신뢰 목록 {c.get('trust_tier')}, 활성 기록이 촬영 1건"}
    return None


def danger_from_provenance(prov: dict[str, Any]) -> list[dict]:
    out = [{"code": "ai_mark", "label": "AI 생성 표식", "detail": m} for m in prov.get("ai_marks") or []]
    c = prov.get("c2pa") or {}
    # 해시 불일치만 '서명 뒤 파일이 바뀜'이다. 인증서 만료·신뢰 목록 밖은 metadata_checks의 정황 감점으로 간다.
    hash_fail = [f for f in c.get("failures") or [] if f and "hash" in f.lower() and "mismatch" in f.lower()]
    if c.get("present") and hash_fail:
        out.append({"code": "c2pa_tampered", "label": "C2PA 서명 뒤 파일이 바뀜", "detail": ", ".join(hash_fail)})
    return out


def decide(loss: dict[str, Any], decisive_danger: list[dict], original: dict | None,
           items: list[dict]) -> dict[str, Any]:
    lines = [{"code": "base", "label": "기본 점수", "points": BASE, "kind": "기준", "detail": ""},
             {"code": "loss", "label": f"손실 {loss['level']} {loss['label']}", "points": loss["penalty"],
              "kind": "손실", "detail": " ".join(loss["reasons"])}]
    lines += items
    raw = sum(float(x["points"]) for x in lines)
    score = max(0.0, min(100.0, raw))
    if decisive_danger:
        verdict, score = "위험", min(score, DANGER_CAP)
    elif original:
        verdict, score = "원본 확인", max(score, ORIGINAL_FLOOR)
    elif score <= SUSPECT_MAX:
        verdict = "위험 의심"
    elif score <= CHECK_MAX:
        verdict = "확인 필요"
    else:
        verdict = "신뢰 가능"
    actions = list(NEXT_ACTIONS[verdict])
    if verdict in ("확인 필요", "위험 의심") and loss["level"] in ("L2", "L3", "L4"):
        actions.insert(0, "원본 파일을 먼저 요청(지금 파일은 원본에서 멀다)")
    return {"verdict": verdict, "score": round(score, 1), "raw_score": round(raw, 1), "lines": lines,
            "decisive": decisive_danger or ([original] if original else []), "next_actions": actions}
