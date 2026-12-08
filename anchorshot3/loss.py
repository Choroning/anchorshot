"""S1 손실 진단: 파일이 카메라 원본에서 얼마나 멀어졌는지 L0–L4로 매긴다.

경계값은 시험 세트로 맞추기 전의 초기값이다(docs/DESIGN.md 2-2).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 등급별 감점과 포렌식 신뢰 계수 r
LEVELS = {
    "L0": (0, 1.0, "카메라 원본"),
    "L1": (-5, 0.8, "가벼운 변환"),
    "L2": (-10, 0.5, "재압축 1회"),
    "L3": (-15, 0.3, "여러 번 재압축"),
    "L4": (-25, 0.1, "캡처"),
}

# 휴대폰·모니터 화면 해상도(스크린샷 판별용 휴리스틱 목록, 가로세로 구분 없음)
SCREEN_SIZES = {
    (1080, 2340), (1080, 2400), (1080, 2316), (1080, 2220), (1440, 3088), (1440, 3120), (1440, 3200),
    (1170, 2532), (1179, 2556), (1284, 2778), (1290, 2796), (1206, 2622), (1320, 2868),
    (1125, 2436), (1242, 2688), (828, 1792), (750, 1334), (1242, 2208),
    (1920, 1080), (2560, 1440), (3840, 2160), (1366, 768), (1440, 900), (1920, 1200),
    (2560, 1600), (2880, 1800), (3024, 1964), (3456, 2234),
}

CAMERA_QUALITY_MIN = 90   # 휴대폰 카메라가 내는 JPEG 품질의 하한으로 가정
HEAVY_QUALITY_MAX = 70    # 이 아래면 여러 번 재압축된 것으로 본다
SMALL_LONG_SIDE = 1000


@dataclass
class LossResult:
    level: str
    penalty: int
    r: float
    label: str
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"level": self.level, "penalty": self.penalty, "r": self.r,
                "label": self.label, "reasons": self.reasons}


def _make(level: str, reasons: list[str]) -> LossResult:
    p, r, label = LEVELS[level]
    return LossResult(level, p, r, label, reasons)


def is_screen_size(w: int, h: int) -> bool:
    return (w, h) in SCREEN_SIZES or (h, w) in SCREEN_SIZES


def diagnose(facts: dict[str, Any]) -> LossResult:
    fmt = facts.get("format")
    w, h = facts.get("width", 0), facts.get("height", 0)
    long_side = max(w, h)
    q = facts.get("jpeg_quality")
    has_camera = bool(facts.get("make")) and bool(facts.get("taken_at"))
    thumb = (facts.get("thumbnail") or {}).get("present", False)

    if fmt in ("PNG", "WEBP") and not facts.get("make") and is_screen_size(w, h):
        return _make("L4", [f"{fmt} 형식이고 크기 {w}×{h}가 화면 해상도와 같아 스크린샷으로 보입니다."])

    if has_camera and fmt in ("JPEG", "MPO", "HEIF"):
        reasons = [f"카메라 기록({facts.get('make')} {facts.get('model') or ''}, 촬영 시각)이 있습니다."]
        editor = facts.get("_editors") or []
        if editor:
            return _make("L1", reasons + [f"편집 프로그램({', '.join(editor)})으로 다시 저장된 파일입니다."])
        if fmt == "HEIF":
            return _make("L0", reasons + ["HEIC 원본 형식입니다."])
        if q is not None and q >= CAMERA_QUALITY_MIN:
            # 갤럭시 원본처럼 내장 미리보기가 없는 기종도 있어 미리보기는 L0 조건에 넣지 않는다
            return _make("L0", reasons + [f"JPEG 품질 약 {q}" + (", 내장 미리보기 있음" if thumb else "") + "."])
        return _make("L1", reasons + [f"JPEG 품질이 약 {q}로 카메라 원본보다 낮습니다."])

    if facts.get("make") and not facts.get("taken_at"):
        return _make("L1", ["기종 정보는 있지만 촬영 시각이 없어 메타데이터가 일부 지워진 것으로 보입니다."])

    if fmt in ("PNG", "WEBP", "AVIF", "HEIF"):
        return _make("L1", [f"카메라 기록이 없는 {fmt} 파일입니다. 생성·편집 도구가 바로 낸 파일일 수 있습니다."])

    # 카메라 기록이 없는 JPEG
    if (q is not None and q < HEAVY_QUALITY_MAX) or long_side < SMALL_LONG_SIDE:
        return _make("L3", [f"카메라 기록이 없고 JPEG 품질 약 {q}, 긴 변 {long_side}px로 여러 번 재압축된 것으로 보입니다."])
    return _make("L2", [f"카메라 기록이 없는 JPEG(품질 약 {q}, 긴 변 {long_side}px)라 메신저·SNS를 한 번 거친 것으로 보입니다."])
