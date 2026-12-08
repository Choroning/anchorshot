"""The nine deterministic checks ("근거 체크리스트").

Each check returns a status — pass / warn / fail / none — plus a factual
Korean sentence. No probabilities: every line states what the file or the
intake record shows, so a desk editor can repeat the reasoning out loud.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Callable

from .geo import fmt_km, haversine_km, nearest_place

PASS, WARN, FAIL, NONE = "pass", "warn", "fail", "none"

LABELS = {
    "c2pa": "C2PA 원본 서명",
    "ai_label": "AI 생성 표식",
    "camera_meta": "카메라 촬영 정보",
    "transit": "메신저·SNS·캡처 흔적",
    "capture_time": "촬영 시각",
    "location": "촬영 위치",
    "edits": "편집 흔적",
    "duplicate": "중복·재사용",
    "ledger": "접수 박제",
}
ORDER = list(LABELS)

AI_TOOL_RE = re.compile(
    r"midjourney|dall[\s·\-]?e|stable[\s\-]?diffusion|novelai|firefly|imagen|gemini|openai|"
    r"comfyui|automatic1111|flux|leonardo|ideogram|runway|sora|nano[\s\-]?banana|bing image creator|"
    r"microsoft designer|grok",
    re.I,
)
EDITOR_RE = re.compile(
    r"photoshop|lightroom|snapseed|gimp|picsart|meitu|snow|b612|canva|pixlr|affinity|"
    r"capture one|luminar|facetune|faceapp|vsco|foodie|polarr|photopea|paint\.net|pixelmator|"
    r"darktable|express",
    re.I,
)
TRANSIT_NAME_PATTERNS = [
    (re.compile(r"^KakaoTalk_(Photo_)?\d{4}", re.I), "카카오톡 저장 파일명"),
    (re.compile(r"IMG-\d{8}-WA\d+", re.I), "WhatsApp 저장 파일명"),
    (re.compile(r"^\d{8,}_\d+_\d+_[no]\.(jpe?g|webp)$", re.I), "페이스북·인스타그램 저장 파일명"),
    (re.compile(r"^photo_\d{4}-\d{2}-\d{2}", re.I), "텔레그램 저장 파일명"),
    (re.compile(r"^received_\d+", re.I), "메신저 수신 파일명"),
    (re.compile(r"screenshot|screen shot|스크린샷|화면 ?캡처|capture_\d", re.I), "화면 캡처 파일명"),
]
MESSENGER_LONG_EDGES = {720, 960, 1080, 1280, 1440, 1600, 2048}
TIER_KO = {"official": "공식 C2PA 신뢰 목록", "interim": "C2PA 임시 신뢰 목록(2026-01 동결)",
           "demo": "시연용 데모 인증서 목록(실제 제조사 아님)"}


@dataclass
class Check:
    key: str
    label: str
    status: str
    title: str
    detail: str = ""


def _dt(v: Any) -> datetime | None:
    if v is None or isinstance(v, datetime):
        return v
    return datetime.fromisoformat(v)


def _human_delta(seconds: float) -> str:
    s = abs(seconds)
    if s < 90:
        return f"{int(round(s))}초"
    if s < 90 * 60:
        return f"{int(round(s / 60))}분"
    if s < 48 * 3600:
        h = s / 3600
        return f"{h:.0f}시간" if h >= 10 else f"{h:.1f}시간".replace(".0시간", "시간")
    return f"{int(s // 86400)}일"


def _fmt_dt(d: datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M")


# ── 1. C2PA ────────────────────────────────────────────────────────────────
def check_c2pa(f: dict, ctx: dict) -> Check:
    k = "c2pa"
    live = ctx.get("live")
    m = f.get("c2pa") or {}
    if m.get("present") and m.get("state") == "Invalid":
        codes = ", ".join(m.get("failures") or []) or "검증 실패"
        return Check(k, LABELS[k], FAIL, "서명 이후 파일이 바뀌었습니다",
                     f"C2PA 서명은 있으나 내용이 서명 당시와 다릅니다 ({codes}).")
    if live:
        lat = (_dt(ctx["received_at"]) - _dt(live["captured_at"])).total_seconds()
        if 0 <= lat <= 60:
            return Check(k, LABELS[k], WARN, "브라우저 촬영 경로로 접수",
                         f"확인값 발급 후 {_human_delta(lat)} 만에 접수했습니다. 확인값은 카메라 촬영 여부나 사진의 진위를 증명하지 않습니다.")
        return Check(k, LABELS[k], WARN, "라이브 촬영 접수 지연",
                     f"촬영 후 {_human_delta(lat)} 뒤에 접수되었습니다(기준 60초).")
    if not m.get("present"):
        tmk = f.get("trustmark") or {}
        if tmk.get("found"):
            return Check(k, LABELS[k], WARN, "서명은 없지만 TrustMark 워터마크가 남아 있음",
                         "C2PA 기록을 되찾는 데 쓰는 Adobe TrustMark 워터마크가 들어 있습니다. 원래 Content Credentials가 붙어 있던 파일이 "
                         "전송·편집 중 기록을 잃었을 수 있으니 원본 파일을 요청하세요." + (f" (워터마크 ID {tmk['id']})" if tmk.get("id") else ""))
        return Check(k, LABELS[k], NONE, "서명 없음",
                     "이 파일에는 C2PA 서명이 없습니다. 아직 대부분의 휴대폰 사진은 서명 없이 저장됩니다.")
    signer = m.get("signer") or "알 수 없는 서명자"
    if m.get("ai_generated"):
        return Check(k, LABELS[k], WARN, "유효한 서명 — 단, 촬영 기록이 아님",
                     f"{signer}의 서명은 유효하지만, 서명 내용은 카메라 촬영이 아닌 생성 기록입니다.")
    # 촬영 원본은 활성 기록의 작업이 촬영 1건뿐일 때만 인정한다. 체인 어딘가에 촬영이 있다고 원본으로 보지 않는다(옛 저장 데이터는 capture로 대체)
    original = m.get("captured_original", m.get("capture"))
    if m.get("state") == "Trusted" and m.get("capture") and not original and not m.get("anchorshot"):
        return Check(k, LABELS[k], WARN, "촬영 뒤 편집된 기록",
                     f"{signer}의 서명은 유효하지만, 활성 기록이 촬영 1건이 아니라 편집을 이어받은 기록입니다. 촬영 시점의 기기 증명으로 인정하지 않습니다.")
    if m.get("state") == "Trusted" and original and not m.get("anchorshot"):
        what = "촬영 시점 기기 서명"
        tier = TIER_KO.get(m.get("trust_tier") or "", "신뢰 목록")
        return Check(k, LABELS[k], PASS, f"{signer} 서명 확인",
                     f"{tier}에 있는 {signer}의 {what}이며, 서명 이후 파일이 바뀌지 않았습니다.")
    if m.get("anchorshot") or m.get("state") == "Trusted":
        return Check(k, LABELS[k], WARN, "접수·처리 서명 확인",
                     "이 서명은 파일의 접수·처리 기록입니다. 촬영 시점의 기기 증명으로 인정하지 않습니다.")
    return Check(k, LABELS[k], WARN, "신뢰 목록 밖 서명자",
                 f"서명 자체는 유효하지만 서명자({signer})가 신뢰 목록에 없습니다.")


# ── 2. AI label ────────────────────────────────────────────────────────────
def check_ai_label(f: dict, ctx: dict) -> Check:
    k = "ai_label"
    found = []
    m = f.get("c2pa") or {}
    if m.get("ai_generated"):
        found.append(f"C2PA 생성 기록({m.get('generator') or m.get('signer')})")
    x = f.get("xmp") or {}
    dst = x.get("digital_source_type") or ""
    if "Algorithmic" in dst or "Synthetic" in dst:
        found.append(f"IPTC DigitalSourceType={dst}")
    for field in ("software",):
        v = f.get(field) or ""
        if AI_TOOL_RE.search(v):
            found.append(f"Software={v}")
    tool = x.get("creator_tool") or ""
    if AI_TOOL_RE.search(tool):
        found.append(f"CreatorTool={tool}")
    wm = f.get("watermark") or {}
    if wm.get("found"):
        found.append(f"비가시 워터마크: {wm['found']}" + (f"({wm['match']} 일치)" if wm.get("match") else ""))
    png = f.get("png_text") or {}
    if "parameters" in png and "Steps:" in png.get("parameters", ""):
        found.append("PNG 생성 파라미터(Stable Diffusion)")
    elif "prompt" in png or "workflow" in png:
        found.append("PNG 생성 워크플로(ComfyUI)")
    oa = (f.get("vendor") or {}).get("openai") or {}
    if oa.get("checked"):
        sy, cp = oa.get("synthid") or {}, oa.get("c2pa") or {}
        if sy.get("outcome") == "detected":
            found.append("OpenAI 출처 API: SynthID 워터마크 검출" + (f"({sy['model']})" if sy.get("model") else ""))
        if cp.get("outcome") == "detected":
            found.append("OpenAI 출처 API: OpenAI 생성 C2PA 기록" + (f"({cp['model']})" if cp.get("model") else ""))
    if found:
        return Check(k, LABELS[k], FAIL, "AI 생성 표식 발견", " · ".join(found))
    read = ("C2PA·IPTC·생성 도구 흔적" + (" · 오픈 워터마크(Stable Diffusion)" if wm.get("checked") else "")
            + (" · OpenAI 출처 API(SynthID)" if oa.get("checked") else ""))
    noise = f.get("noise") or {}
    freq = f.get("freq") or {}
    refs = []
    if noise.get("checked"):
        refs.append(f"센서 노이즈 잔차 {noise['residual_std']}")
    if freq.get("checked"):
        refs.append(f"주파수 돌출도 {freq['peakiness']}")
    note = f" (참고: {' · '.join(refs)} — 미보정 지표, 판정에는 미반영)" if refs else ""
    return Check(k, LABELS[k], PASS, "AI 생성 표식 없음",
                 f"{read}을 확인했습니다. 표식이 없다는 것이 진짜라는 뜻은 아니므로 '원본 확인' 근거로 쓰지 않습니다.{note}")


# ── 3. Camera metadata ────────────────────────────────────────────────────
def check_camera_meta(f: dict, ctx: dict) -> Check:
    k = "camera_meta"
    live = ctx.get("live")
    if live:
        ua = live.get("device") or "모바일 브라우저"
        return Check(k, LABELS[k], WARN, "브라우저가 촬영 경로를 신고함", f"클라이언트 제공 정보 · {ua}. 실제 촬영 기기는 확인하지 못했습니다.")
    make, model = f.get("make"), f.get("model")
    if (make or model) and f.get("taken_at"):
        name = " ".join(x for x in (make, model) if x)
        if make and model and model.lower().startswith(make.lower()):
            name = model
        lens = f" · {f['lens']}" if f.get("lens") else ""
        return Check(k, LABELS[k], PASS, f"{name}", f"촬영 {_fmt_dt(_dt(f['taken_at']))}{lens}")
    if make or model:
        return Check(k, LABELS[k], WARN, "기기 정보만 있음", "촬영 시각 정보가 없습니다.")
    return Check(k, LABELS[k], WARN, "촬영 정보 없음",
                 "제조사·모델·촬영 시각이 없습니다. 메신저·SNS를 거쳤거나 캡처·생성 이미지일 수 있습니다.")


# ── 4. Transit traces ─────────────────────────────────────────────────────
def check_transit(f: dict, ctx: dict) -> Check:
    k = "transit"
    if ctx.get("live"):
        return Check(k, LABELS[k], WARN, "브라우저 촬영 경로", "접수 전 파일이 어디서 만들어졌는지는 확인하지 못했습니다.")
    signs = []
    name = f.get("filename") or ""
    for rx, label in TRANSIT_NAME_PATTERNS:
        if rx.search(name):
            signs.append(f"{label}({name})")
            break
    w, h = f.get("width") or 0, f.get("height") or 0
    long_edge = max(w, h)
    no_meta = not f.get("make") and not f.get("taken_at")
    if no_meta and long_edge in MESSENGER_LONG_EDGES and f.get("format") in ("JPEG", "WEBP"):
        signs.append(f"메신저 전송 크기(긴 변 {long_edge}px)")
    q = f.get("jpeg_quality")
    if no_meta and q is not None and q <= 85:
        signs.append(f"재압축 품질(추정 {q})")
    if f.get("format") == "PNG" and no_meta and w and h and 1.9 <= max(w, h) / min(w, h) <= 2.4:
        signs.append(f"휴대폰 화면 비율 PNG({w}×{h})")
    if signs:
        return Check(k, LABELS[k], WARN, "재전송·캡처 흔적", " · ".join(signs))
    if f.get("make") or f.get("format") == "HEIF" or (q and q >= 90):
        qtxt = f" · JPEG 품질 추정 {q}" if q else ""
        return Check(k, LABELS[k], PASS, "원본 파일 특징", f"메신저 재압축 흔적이 없습니다{qtxt}.")
    return Check(k, LABELS[k], NONE, "판단 근거 부족", "전송 경로를 알 수 있는 정보가 없습니다.")


# ── 5. Capture time ───────────────────────────────────────────────────────
def check_capture_time(f: dict, ctx: dict) -> Check:
    k = "capture_time"
    received = _dt(ctx["received_at"])
    live = ctx.get("live")
    taken = _dt(live["captured_at"]) if live else _dt(f.get("taken_at"))
    if taken is None:
        return Check(k, LABELS[k], NONE, "촬영 시각 정보 없음", "파일에 촬영 시각이 기록되어 있지 않습니다.")
    ev = ctx.get("event") or {}
    started = _dt(ev.get("started_at"))
    ahead = (taken - received).total_seconds()
    if ahead > 300:
        return Check(k, LABELS[k], FAIL, "접수 시각보다 미래",
                     f"촬영 시각({_fmt_dt(taken)})이 접수 시각보다 {_human_delta(ahead)} 늦습니다. 시계 조작 또는 위조된 정보입니다.")
    if started and (started - taken).total_seconds() > 600:
        before = (started - taken).total_seconds()
        return Check(k, LABELS[k], FAIL, "사건 발생 전 촬영",
                     f"사건 발생({_fmt_dt(started)})보다 {_human_delta(before)} 전({_fmt_dt(taken)})에 찍힌 사진입니다.")
    age = (received - taken).total_seconds()
    if age > 7 * 86400:
        return Check(k, LABELS[k], WARN, "오래된 사진", f"{_fmt_dt(taken)} 촬영 — 접수 {_human_delta(age)} 전입니다.")
    parts = []
    if started:
        parts.append(f"사건 발생 {_human_delta((taken - started).total_seconds())} 후 촬영")
    parts.append(f"접수 {_human_delta(age)} 전 촬영" if age >= 1 else "촬영 직후 접수")
    return Check(k, LABELS[k], PASS, _fmt_dt(taken), " · ".join(parts))


# ── 6. Location ───────────────────────────────────────────────────────────
def check_location(f: dict, ctx: dict) -> Check:
    k = "location"
    live = ctx.get("live")
    point = None
    source = "사진 GPS"
    if f.get("gps"):
        point = f["gps"]
    elif live and ctx.get("device_location"):
        point, source = ctx["device_location"], "촬영 순간 기기 위치"
    if not point:
        return Check(k, LABELS[k], NONE, "위치 정보 없음",
                     "위치가 기록되지 않았습니다(제보자가 위치 제공을 원하지 않았거나 전송 중 제거됨).")
    place, _ = nearest_place(point["lat"], point["lng"])
    ev = ctx.get("event") or {}
    if ev.get("lat") is not None:
        r = float(ev.get("radius_km") or 5)
        d = haversine_km(point["lat"], point["lng"], ev["lat"], ev["lng"])
        where = f"{source} 기준 사건 지점에서 {fmt_km(d)} ({place} 인근)"
        if d <= r:
            return Check(k, LABELS[k], PASS, f"사건 지점 {fmt_km(d)}", where)
        if d <= 3 * r:
            return Check(k, LABELS[k], WARN, f"사건 지점 {fmt_km(d)}", where + f" — 설정 반경 {fmt_km(r)} 밖")
        return Check(k, LABELS[k], FAIL, f"사건 지점에서 {fmt_km(d)}", where + " — 사건과 다른 장소입니다.")
    dev = ctx.get("device_location")
    if dev and source == "사진 GPS":
        d = haversine_km(point["lat"], point["lng"], dev["lat"], dev["lng"])
        status = PASS if d <= 5 else WARN
        return Check(k, LABELS[k], status, f"{place} 인근", f"사진 위치와 제보 당시 기기 위치 차이 {fmt_km(d)}")
    return Check(k, LABELS[k], NONE, f"{place} 인근", f"{source}가 있지만 비교할 사건 위치가 설정되지 않았습니다.")


# ── 7. Edit traces ────────────────────────────────────────────────────────
def check_edits(f: dict, ctx: dict) -> Check:
    k = "edits"
    if ctx.get("live"):
        return Check(k, LABELS[k], WARN, "촬영 전 편집 여부 미확인", "브라우저 촬영 경로만으로는 제출 전 편집 여부를 증명할 수 없습니다.")
    signs = []
    sw = f.get("software") or ""
    if EDITOR_RE.search(sw):
        signs.append(f"{sw}로 저장")
    x = f.get("xmp") or {}
    for agent in x.get("history_agents", []) or []:
        if EDITOR_RE.search(agent) and agent not in sw:
            signs.append(f"편집 이력: {agent}")
    if x.get("photoshop_history"):
        signs.append("Photoshop 작업 이력")
    m = f.get("c2pa") or {}
    if m.get("ai_inference"):
        signs.append("작업 기록에 생성형 AI 사용 표시(com.adobe.inference)")
    if m.get("edit_actions"):
        from ..c2pa_svc import ACTION_KO  # local import keeps engine importable without c2pa
        acts = ", ".join(ACTION_KO.get(a, a) for a in m["edit_actions"])
        signs.append(f"C2PA 편집 기록: {acts}")
        steps = [s for s in m.get("history") or [] if s.get("actions") and not str(s.get("app", "")).startswith("AnchorShot")]
        if steps:  # 단계별로 어떤 앱이 무엇을 했는지 순서대로 — 데스크가 "누가 언제 손댔나"를 한 줄로 읽는다
            signs.append("제작 이력: " + " → ".join(
                f"{s['app'] or '앱 미상'}({'·'.join(a['label'] for a in s['actions'])})" for s in steps))
    taken, modified = _dt(f.get("taken_at")), _dt(f.get("modified_at"))
    if taken and modified and (modified - taken).total_seconds() > 120:
        signs.append(f"촬영 {_human_delta((modified - taken).total_seconds())} 뒤 다시 저장됨({_fmt_dt(modified)})")
    fx = f.get("forensics") or {}
    for sig in fx.get("signals") or []:
        signs.append(sig)
    if signs:
        return Check(k, LABELS[k], WARN, "편집·조작 흔적 있음", " · ".join(signs))
    return Check(k, LABELS[k], PASS, "편집 흔적 없음", "편집 프로그램·재저장·편집 기록·포렌식 국소 이상이 없습니다.")


# ── 8. Duplicates / known fakes ───────────────────────────────────────────
def check_duplicate(f: dict, ctx: dict) -> Check:
    k = "duplicate"
    dups = ctx.get("duplicates") or []
    fakes = [d for d in dups if d["kind"] == "known_fake"]
    if fakes:
        d = min(fakes, key=lambda x: x["distance"])
        return Check(k, LABELS[k], FAIL, "알려진 가짜 사진과 같은 장면",
                     f"가짜 목록 등록 사진과 일치(지문 차이 {d['distance']}/64) — {d['label']}")
    ang = ctx.get("angle_request") or {}
    if ang.get("same"):
        return Check(k, LABELS[k], WARN, "추가 촬영 요청에 같은 사진이 왔음",
                     f"다른 각도로 새로 찍어 달라고 요청했는데, 이전 제보 #{ang['parent']}와 같은 장면입니다(지문 차이 {ang['distance']}/64). "
                     "미리 준비한 사진을 다시 보냈을 수 있습니다.")
    same = [d for d in dups if d["kind"] == "same_file"]
    if same:
        return Check(k, LABELS[k], WARN, "같은 파일이 이미 접수됨", f"{same[0]['label']}와 바이트 단위로 같은 파일입니다.")
    tips = [d for d in dups if d["kind"] == "tip"]
    if tips:
        d = min(tips, key=lambda x: x["distance"])
        extra = f" 외 {len(tips) - 1}건" if len(tips) > 1 else ""
        return Check(k, LABELS[k], WARN, "다른 제보와 같은 장면",
                     f"{d['label']}과 같은 장면(지문 차이 {d['distance']}/64){extra}입니다. 원 촬영자를 확인하세요.")
    if ang:
        return Check(k, LABELS[k], PASS, "요청한 추가 촬영이 새 사진으로 옴",
                     f"이전 제보 #{ang['parent']}와 다른 사진입니다(지문 차이 {ang['distance']}/64). 같은 장소·장면인지는 기자가 두 사진을 비교해 판단하세요.")
    return Check(k, LABELS[k], PASS, "처음 들어온 사진", "기존 제보·가짜 목록과 겹치지 않습니다.")


# ── 9. Ledger ─────────────────────────────────────────────────────────────
def check_ledger(f: dict, ctx: dict) -> Check:
    k = "ledger"
    led = ctx.get("ledger")
    if not led:
        return Check(k, LABELS[k], WARN, "박제 대기", "접수 기록이 아직 해시 체인에 들어가지 않았습니다.")
    head = f"해시 체인 #{led['seq']} · {led['entry_hash'][:12]}…"
    ots = led.get("ots")
    if ots == "disabled":
        return Check(k, LABELS[k], NONE, "외부 타임스탬프 제출 꺼짐", head + " · 이 시제품은 외부 제출을 사용하지 않습니다.")
    if ots == "confirmed":
        return Check(k, LABELS[k], PASS, "비트코인 블록에 박제됨", head)
    if ots == "submitted":
        return Check(k, LABELS[k], PASS, "접수 시각 박제",
                     head + " · 비트코인 타임스탬프 제출 완료(블록 확정까지 보통 수 시간)")
    return Check(k, LABELS[k], WARN, "체인 기록 완료, 외부 앵커 대기", head)


CHECKS: list[Callable[[dict, dict], Check]] = [
    check_c2pa, check_ai_label, check_camera_meta, check_transit, check_capture_time,
    check_location, check_edits, check_duplicate, check_ledger,
]


def run_checks(facts: dict, ctx: dict) -> list[dict]:
    return [asdict(fn(facts, ctx)) for fn in CHECKS]


def verdict(results: list[dict]) -> str:
    """verified | review | danger (원본 확인 / 확인 필요 / 위험)."""
    by = {r["key"]: r["status"] for r in results}
    if any(s == FAIL for s in by.values()):
        return "danger"
    if by.get("c2pa") == PASS:
        return "verified"
    return "review"


def score(results: list[dict]) -> tuple[int, int]:
    return sum(1 for r in results if r["status"] == PASS), len(results)
