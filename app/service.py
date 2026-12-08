"""Intake pipeline: bytes in -> facts -> context -> checks -> ledger."""
from __future__ import annotations

import os
import re
import secrets
import threading
from datetime import datetime, timedelta
from typing import Any

from anchorshot3 import pipeline as v3pipe
from anchorshot3.archive import Archive as V3Archive

from . import c2pa_svc, db, ledger, registry, vendors
from .config import DATA_DIR, FILES_DIR, KST, MAX_UPLOAD_BYTES, MAX_TIPS, MAX_TOTAL_BYTES
from .engine import checks as C
from .engine.extract import extract_facts, make_preview

# v3: 판정·점수는 anchorshot3가 내고, 옛 9개 항목은 데스크에 참고로만 남긴다
V3_ARCHIVE = DATA_DIR / "v3_archive"


def _demo_anchors() -> None:
    # 시연 서버의 데모 카메라 인증서를 v3 판독기도 신뢰하게 한다(등급은 'demo'로 표시)
    from anchorshot3 import provenance
    from .pki import trust_anchors_pem
    try:
        provenance.set_extra_trust_anchors(trust_anchors_pem())
    except Exception:
        pass


_demo_anchors()
V3_CODE = {"위험": "danger", "원본 확인": "verified"}  # 나머지(위험 의심·확인 필요·신뢰 가능)는 review


def _v3_analyze(data: bytes, filename: str | None, received: datetime, link: dict | None,
                contact: str | None, seed: bool, openai_result: dict | None, *, uploader: str | None = None,
                parent_device: dict | None = None, device_location: dict | None = None,
                live_at: datetime | None = None, depth: str = "light") -> dict:
    started = (link or {}).get("started_at")
    # 현장 정보의 장소: 사진 GPS가 없으면 제보자가 동의한 기기 위치, 그다음 사건 링크 위치
    loc = ({"lat": device_location["lat"], "lng": device_location["lng"], "source": "제보 기기 위치(동의)"}
           if device_location else
           {"lat": link["lat"], "lng": link["lng"], "source": f"사건 위치({link.get('place_label') or link['title']})"}
           if link and link.get("lat") is not None and link.get("lng") is not None else None)
    r = v3pipe.analyze(
        data, filename=filename or "", received_at=received, received_via="link" if link else "upload",
        event_time=datetime.fromisoformat(started) if started else None, event_id=(link or {}).get("slug"),
        reporter=(contact or "").strip() or None, archive_root=V3_ARCHIVE, add_to_archive=False,
        use_reverse=not seed, write_ledger=False,
        openai_result=openai_result or {"checked": False, "reason": "OPENAI_API_KEY 없음"},
        uploader_device=uploader, parent_device=parent_device, scene_location=loc, scene_time=live_at,
        use_weather=not seed, depth=depth)
    d = r["decision"]
    pv = r["provenance"]
    # 깊은 확인이 "끝났다"와 "각 확인이 실제로 돌았다"를 구분해 데스크에 보여 준다
    providers = {
        "OpenAI 출처 확인(SynthID·C2PA)": (pv["checked"]["openai"], pv["not_checked_reasons"].get("openai")),
        "지워진 C2PA 되찾기(Adobe)": (pv["checked"]["recovered"], pv["not_checked_reasons"].get("recovered")),
        "역이미지 검색(Google Vision)": (r["reverse_search"].get("checked", False), r["reverse_search"].get("reason")),
        "AI 생성·얼굴 합성 탐지(Sightengine)": (r["detectors"]["sightengine"].get("checked", False),
                                          r["detectors"]["sightengine"].get("reason")),
    }
    return {"depth": r["depth"], "deep_pending": r["deep_pending"],
            "providers": {k: {"ok": bool(ok), "reason": None if ok else why} for k, (ok, why) in providers.items()},
            "verdict": d["verdict"], "score": d["score"], "lines": d["lines"], "decisive": d["decisive"],
            "next_actions": d["next_actions"], "loss": r["loss"], "ai_marks": r["provenance"]["ai_marks"],
            "device": r["device"], "scene": r["scene"],
            "archive_matches": [{k: m[k] for k in ("photo_id", "kind", "relation", "first_seen", "source", "detail")}
                                for m in r["archive_matches"]]}


def _v3_code(v3: dict | None, fallback: str) -> str:
    return V3_CODE.get(v3["verdict"], "review") if v3 else fallback


def _v3_store(data: bytes, sha256: str, received: datetime, link: dict | None, contact: str | None, code: str) -> None:
    a = V3Archive(V3_ARCHIVE)
    try:
        a.add(data, kind="report", first_seen=received.isoformat(), event_id=(link or {}).get("slug"),
              reporter=(contact or "").strip() or None, source=f"제보 #{code}", sha256=sha256, store_file=False)
    finally:
        a.close()

LIGHT_OPENAI_TIMEOUT_S = 5
EXT_BY_MIME = {"image/jpeg": "jpg", "image/png": "png", "image/heic": "heic", "image/webp": "webp",
               "image/avif": "avif", "image/tiff": "tif", "image/gif": "gif"}
LIVE_MAX_AGE_S = 120


class IntakeError(ValueError):
    pass


def now() -> datetime:
    return datetime.now(KST)


def device_from_ua(ua: str | None) -> str:
    ua = ua or ""
    os_ = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else
           "Android" if "Android" in ua else "Mac" if "Macintosh" in ua else
           "Windows" if "Windows" in ua else "기기")
    br = ("Samsung Internet" if "SamsungBrowser" in ua else "카카오톡 인앱" if "KAKAOTALK" in ua else
          "Edge" if "Edg/" in ua else "Chrome" if ("Chrome" in ua or "CriOS" in ua) else
          "Safari" if "Safari" in ua else "브라우저")
    return f"{os_} · {br}"


def issue_live_nonce() -> dict:
    nonce = secrets.token_urlsafe(16)
    t = now().isoformat()
    db.ex("INSERT INTO live_nonces(nonce, issued_at) VALUES (?,?)", (nonce, t))
    return {"nonce": nonce, "issued_at": t}


def _consume_nonce(nonce: str, received: datetime) -> datetime:
    with db.tx() as c:
        row = c.execute("SELECT issued_at, used FROM live_nonces WHERE nonce=?", (nonce,)).fetchone()
        if not row:
            raise IntakeError("라이브 촬영 확인값이 올바르지 않습니다.")
        if row["used"]:
            raise IntakeError("이미 사용된 촬영 확인값입니다.")
        issued = datetime.fromisoformat(row["issued_at"])
        if not 0 <= (received - issued).total_seconds() <= LIVE_MAX_AGE_S:
            raise IntakeError("촬영 후 시간이 너무 지났습니다. 다시 촬영해 주세요.")
        c.execute("UPDATE live_nonces SET used=1 WHERE nonce=?", (nonce,))
    return issued


def _event_ctx(link: dict | None) -> dict | None:
    if not link:
        return None
    return {"lat": link["lat"], "lng": link["lng"], "radius_km": link["radius_km"] or 5,
            "started_at": link["started_at"], "title": link["title"]}


def _next_code(c) -> str:
    n = c.execute("SELECT COUNT(*) AS n FROM tips").fetchone()["n"] + 1
    return f"T-{n:04d}"


def tip_dir(code: str):
    d = FILES_DIR / code
    d.mkdir(parents=True, exist_ok=True)
    return d


def _thread_ids(parent_id: int | None) -> tuple[int, ...]:
    ids = []
    while parent_id:
        ids.append(parent_id)
        row = db.q1("SELECT parent_tip_id FROM tips WHERE id=?", (parent_id,))
        parent_id = row["parent_tip_id"] if row else None
    return tuple(ids)


def process_intake(
    data: bytes, filename: str | None, *, link: dict | None, method: str = "upload",
    live_nonce: str | None = None, device_location: dict | None = None, description: str | None = None,
    contact: str | None = None, request_token: str | None = None, user_agent: str | None = None,
    received_at: datetime | None = None, live_captured_at: datetime | None = None, seed: bool = False,
    on_ledger=None,
) -> dict:
    if not data:
        raise IntakeError("파일이 비어 있습니다.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise IntakeError("파일이 너무 큽니다(최대 8MB).")
    if method not in ("upload", "live"):
        raise IntakeError("지원하지 않는 접수 방식입니다.")
    received = received_at or now()
    try:
        facts = extract_facts(data, filename)
    except Exception:
        raise IntakeError("사진 파일만 올릴 수 있습니다.")
    facts["c2pa"] = c2pa_svc.read_manifest(data, facts["mime"])
    # 접수는 가벼운 확인만 한다. 외부 API 중 OpenAI SynthID·C2PA 확인만 예외로 여기서 부른다:
    # 무료·동기 응답이고 검출되면 바로 위험 확정이라서. 늦거나 한도(429)에 걸리면 깊은 확인에서 다시 한다
    if not seed:
        facts["vendor"] = {"openai": vendors.openai_check(data, facts["mime"], facts.get("filename"),
                                                          timeout=LIGHT_OPENAI_TIMEOUT_S)}

    request = None
    parent_id = None
    if request_token:
        request = db.q1("SELECT * FROM requests WHERE token=?", (request_token,))
        if not request:
            raise IntakeError("원본 요청 링크가 올바르지 않습니다.")
        if request["fulfilled_tip_id"]:
            raise IntakeError("이미 제출이 완료된 원본 요청입니다.")
        parent_id = request["tip_id"]
        if request["kind"] == "angle" and method != "live":
            raise IntakeError("이 요청은 지금 현장에서 새로 촬영해야 합니다. '지금 촬영하기'를 눌러 주세요.")
        if link is None:
            p = db.q1("SELECT link_id FROM tips WHERE id=?", (parent_id,))
            if p and p["link_id"]:
                link = dict(db.q1("SELECT * FROM links WHERE id=?", (p["link_id"],)))

    live = None
    if method == "live":
        captured = live_captured_at or (_consume_nonce(live_nonce, received) if live_nonce else None)
        if captured is None:
            raise IntakeError("라이브 촬영 확인값이 없습니다.")
        live = {"captured_at": captured.isoformat(), "device": device_from_ua(user_agent)}

    ctx: dict[str, Any] = {
        "received_at": received.isoformat(),
        "event": _event_ctx(link),
        "device_location": device_location,
        "live": live,
        "duplicates": registry.find_matches(facts["phash"], facts["sha256"], _thread_ids(parent_id)),
    }
    if request and request["kind"] == "angle":
        prev = db.q1("SELECT code, phash FROM tips WHERE id=?", (parent_id,))
        d = registry._dist(facts["phash"], prev["phash"])
        ctx["angle_request"] = {"parent": prev["code"], "distance": d, "same": d <= registry.THRESHOLD}
    ext = EXT_BY_MIME.get(facts["mime"], "bin")
    title = (link or {}).get("title") or "일반 제보"
    parent_device = None
    if parent_id:
        pf = db.jload((db.q1("SELECT facts FROM tips WHERE id=?", (parent_id,)) or {"facts": None})["facts"], {})
        parent_device = {"make": pf.get("make"), "model": pf.get("model")}
    ctx["uploader"] = device_from_ua(user_agent) if user_agent else None
    ctx["parent_device"] = parent_device
    ctx["v3"] = _v3_analyze(data, filename, received, link, contact, seed,
                            (facts.get("vendor") or {}).get("openai"),
                            uploader=ctx["uploader"], parent_device=parent_device, device_location=device_location,
                            live_at=datetime.fromisoformat(live["captured_at"]) if live else None)
    ctx["deep"] = {"state": "none"}

    with db.tx() as c:
        if c.execute("SELECT COUNT(*) FROM tips").fetchone()[0] >= MAX_TIPS:
            raise IntakeError("시연 서버의 접수 한도에 도달했습니다.")
        if c.execute("SELECT COALESCE(SUM(size), 0) FROM tips").fetchone()[0] + len(data) > MAX_TOTAL_BYTES:
            raise IntakeError("시연 서버의 저장 한도에 도달했습니다.")
        if request:
            current = c.execute("SELECT fulfilled_tip_id FROM requests WHERE id=?", (request["id"],)).fetchone()
            if not current or current["fulfilled_tip_id"]:
                raise IntakeError("이미 제출이 완료된 원본 요청입니다.")
        code = _next_code(c)
        cur = c.execute(
            "INSERT INTO tips(code, public_id, receipt_token, link_id, parent_tip_id, request_id, received_at, method, "
            "title, description, contact, filename, mime, ext, size, sha256, phash, facts, context, seed) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (code, secrets.token_urlsafe(6).replace("-", "x").replace("_", "y"), secrets.token_urlsafe(18),
             (link or {}).get("id"), parent_id, request["id"] if request else None, received.isoformat(), method,
             title, (description or "").strip()[:1000], (contact or "").strip()[:100], facts["filename"],
             facts["mime"], ext, facts["size"], facts["sha256"], facts["phash"], db.jdump(facts), db.jdump(ctx),
             1 if seed else 0),
        )
        tip_id = cur.lastrowid
        led = ledger.append(c, tip_id, code, facts["sha256"], received.isoformat())
        ctx["ledger"] = led
        results = C.run_checks(facts, ctx)
        verdict = _v3_code(ctx["v3"], C.verdict(results))
        sc = round(ctx["v3"]["score"])
        c.execute("UPDATE tips SET context=?, checks=?, verdict=?, score=?, ledger_seq=? WHERE id=?",
                  (db.jdump(ctx), db.jdump(results), verdict, sc, led["seq"], tip_id))
        if request:
            c.execute("UPDATE requests SET fulfilled_tip_id=?, fulfilled_at=? WHERE id=?",
                      (tip_id, received.isoformat(), request["id"]))
            c.execute("UPDATE tips SET superseded_by=?, status='resolved' WHERE id=?", (tip_id, parent_id))
        c.execute("INSERT INTO audit(tip_id, at, actor, action, note) VALUES (?,?,?,?,?)",
                  (tip_id, received.isoformat(), "제보자", "접수",
                   "라이브 촬영" if live else ("원본 재제출" if request else "파일 업로드")))

    _v3_store(data, facts["sha256"], received, link, contact, code)
    d = tip_dir(code)
    (d / f"original.{ext}").write_bytes(data)
    preview = make_preview(data)
    (d / "preview.jpg").write_bytes(preview)
    (d / "thumb.jpg").write_bytes(make_preview(data, 480, 80))
    if facts["format"] in ("JPEG", "MPO"):
        try:
            import io as _io
            from PIL import Image as _Image, ImageOps as _ImageOps
            from .engine import ela as _ela
            _im = _Image.open(_io.BytesIO(data))
            try:
                _im = _ImageOps.exif_transpose(_im)
            except Exception:
                pass
            (d / "ela.jpg").write_bytes(_ela.render_heatmap(_im))
        except Exception:
            pass
    # 앵커샷이 스스로 서명한 사본은 증명이 되지 않으므로 발급하지 않는다(무결성은 지문·체인·외부 타임스탬프로만)

    def _after_anchor(seq: int):
        refresh_ledger_check(tip_id)
        if on_ledger:
            on_ledger(code)

    if not seed:
        ledger.anchor_async(led["seq"], led["entry_hash"], _after_anchor)
        if needs_deep(link_standard(link), ctx["v3"]["verdict"]):
            schedule_deep(code, "자동(정밀 기준)" if link_standard(link) == "정밀" else "자동(가벼운 확인 결과)",
                          on_ledger)
    return get_tip(code)


def refresh_ledger_check(tip_id: int) -> None:
    with _TIP_LOCK:
        row = db.q1("SELECT facts, context FROM tips WHERE id=?", (tip_id,))
        if not row:
            return
        facts, ctx = db.jload(row["facts"]), db.jload(row["context"])
        st = ledger.status_for_tip(tip_id)
        if st:
            ctx["ledger"] = {"seq": st["seq"], "entry_hash": st["entry_hash"], "ots": st["ots"]}
        results = C.run_checks(facts, ctx)
        v3 = ctx.get("v3")
        db.ex("UPDATE tips SET context=?, checks=?, verdict=?, score=? WHERE id=?",
              (db.jdump(ctx), db.jdump(results), _v3_code(v3, C.verdict(results)),
               round(v3["score"]) if v3 else C.score(results)[0], tip_id))


# ── 가벼운 확인 / 깊은 확인 ────────────────────────────────────────────────
# 접수 때는 가벼운 확인(로컬, 외부 비용 0)만 돈다. 깊은 확인(외부 API)은 아래 경우에만 돈다:
# 정밀 기준 사건의 모든 제보 · 가벼운 결과가 위험 의심 · 속보 기준으로 보도 후보가 된 제보 · 데스크 버튼
# 서명 없는 시민 사진은 대부분 '확인 필요'라서(시험 세트 17/17) 이걸 조건에 넣으면 전부 외부 API를 탄다
STANDARDS = ("속보", "정밀")
DEEP_VERDICTS = ("위험 의심",)
WORSE = ("위험", "위험 의심")
_TIP_LOCK = threading.Lock()


def link_standard(link: dict | None) -> str:
    s = (link or {}).get("standard")
    return s if s in STANDARDS else "속보"


def needs_deep(standard: str, verdict: str) -> bool:
    return standard == "정밀" or verdict in DEEP_VERDICTS


def _set_deep(tip_id: int, state: dict) -> None:
    with _TIP_LOCK:
        row = db.q1("SELECT context FROM tips WHERE id=?", (tip_id,))
        ctx = db.jload(row["context"], {})
        ctx["deep"] = state
        db.ex("UPDATE tips SET context=? WHERE id=?", (db.jdump(ctx), tip_id))


def schedule_deep(code: str, reason: str, on_done=None) -> bool:
    t = db.q1("SELECT id, context FROM tips WHERE code=?", (code,))
    if not t or db.jload(t["context"], {}).get("deep", {}).get("state") in ("running", "done"):
        return False
    _set_deep(t["id"], {"state": "running", "reason": reason, "started_at": now().isoformat()})

    def _go():
        try:
            run_deep(code, reason)
        except Exception as e:  # 외부 API 실패가 접수·데스크를 멈추게 하지 않는다
            _set_deep(t["id"], {"state": "failed", "reason": reason, "error": type(e).__name__})
        if on_done:
            on_done(code)

    if os.environ.get("ANCHORSHOT_DEEP_INLINE") == "1":
        _go()
    else:
        threading.Thread(target=_go, daemon=True).start()
    return True


def run_deep(code: str, reason: str = "데스크 요청") -> dict:
    t = db.q1("SELECT * FROM tips WHERE code=?", (code,))
    data = (FILES_DIR / code / f"original.{t['ext']}").read_bytes()
    ctx = db.jload(t["context"], {})
    link = dict(db.q1("SELECT * FROM links WHERE id=?", (t["link_id"],))) if t["link_id"] else None
    live = ctx.get("live")
    prev_oa = (db.jload(t["facts"], {}).get("vendor") or {}).get("openai")
    # 가벼운 확인에서 이미 답을 받았으면 다시 보내지 않는다(실패했을 때만 재시도)
    oa = prev_oa if (prev_oa or {}).get("checked") else vendors.openai_check(data, t["mime"], t["filename"])
    v3 = _v3_analyze(data, t["filename"], datetime.fromisoformat(t["received_at"]), link, t["contact"], bool(t["seed"]),
                     oa, uploader=ctx.get("uploader"), parent_device=ctx.get("parent_device"),
                     device_location=ctx.get("device_location"),
                     live_at=datetime.fromisoformat(live["captured_at"]) if live else None, depth="deep")
    at = now().isoformat()
    with _TIP_LOCK:
        t = db.q1("SELECT * FROM tips WHERE code=?", (code,))
        ctx, facts = db.jload(t["context"], {}), db.jload(t["facts"], {})
        before = (ctx.get("v3") or {}).get("verdict")
        facts["vendor"] = {"openai": oa}
        ctx["v3_light"] = ctx.get("v3")
        missed = [k for k, p in (v3.get("providers") or {}).items() if not p["ok"]]
        ctx["deep"] = {"state": "done", "reason": reason, "finished_at": at, "before": before, "after": v3["verdict"],
                       "providers": v3.get("providers") or {}, "missed": missed}
        status, published = t["status"], t["published"]
        if status == "flagged":  # 데스크가 이미 위험으로 표시한 판정은 덮지 않는다
            ctx["deep"]["note"] = "데스크 위험 표시 유지"
            db.ex("UPDATE tips SET context=?, facts=? WHERE id=?", (db.jdump(ctx), db.jdump(facts), t["id"]))
            return ctx["deep"]
        ctx["v3"] = v3
        results = C.run_checks(facts, ctx)
        note = f"깊은 확인 완료({reason}): {before} → {v3['verdict']}"
        if missed:
            note += f" · 실행 못 한 확인 {len(missed)}개({', '.join(missed)})"
        if status in ("candidate", "published") and v3["verdict"] in WORSE and before not in WORSE:
            status, published = "hold", 0
            ctx["deep"]["correction"] = True
            note += " · 보도 보류, 이미 나간 기사는 정정 확인 필요"
        db.ex("UPDATE tips SET context=?, facts=?, checks=?, verdict=?, score=?, status=?, published=? WHERE id=?",
              (db.jdump(ctx), db.jdump(facts), db.jdump(results), _v3_code(v3, C.verdict(results)),
               round(v3["score"]), status, published, t["id"]))
        db.ex("INSERT INTO audit(tip_id, at, actor, action, note) VALUES (?,?,?,?,?)",
              (t["id"], at, "앵커샷", "deep", note))
    return ctx["deep"]


def _precise_ready(t, ctx: dict) -> str | None:
    """정밀 기준에서 보도 후보로 올릴 수 없는 이유. 올릴 수 있으면 None."""
    v3 = ctx.get("v3") or {}
    if (ctx.get("deep") or {}).get("state") != "done":
        return "정밀 기준 사건입니다. 깊은 확인이 끝난 뒤에 보도 후보로 지정할 수 있습니다."
    if v3.get("verdict") == "원본 확인":
        return None
    if v3.get("verdict") != "신뢰 가능":
        return f"정밀 기준에서는 '{v3.get('verdict')}' 판정을 보도 후보로 지정할 수 없습니다. 원본 요청이나 현장 추가 촬영으로 확인해 주세요."
    if t["parent_tip_id"] is not None:  # 원본 요청·현장 추가 촬영에 응해 다시 받은 사진
        return None
    return "정밀 기준에서는 신뢰 가능 판정이어도 원본 요청이나 현장 추가 촬영으로 다시 받은 사진이어야 합니다."


# ── read models ───────────────────────────────────────────────────────────
def _place(checks: list[dict], ctx: dict) -> str:
    for r in checks:
        if r["key"] == "location":
            m = re.search(r"\(([^)]*?) 인근\)", r["detail"]) or re.search(r"^(.*?) 인근$", r["title"])
            if m:
                return m.group(1)
    return ""


def get_tip(code: str) -> dict | None:
    t = db.q1("SELECT * FROM tips WHERE code=?", (code,))
    if not t:
        return None
    full = _full(t)
    full["integrity"] = integrity(t)
    return full


def _stored_sha256(code: str, ext: str) -> str | None:
    from .engine.extract import sha256_hex
    p = FILES_DIR / code / f"original.{ext}"
    return sha256_hex(p.read_bytes()) if p.exists() else None


def integrity(t) -> dict | None:
    """Stored original vs. its ledger entry — detects any change after intake."""
    return ledger.verify_tip(t["id"], _stored_sha256(t["code"], t["ext"]))


def verify_stored_files() -> dict:
    bad = 0
    rows = db.q("SELECT t.code, t.ext, l.entry_json FROM tips t JOIN ledger l ON l.tip_id=t.id")
    for r in rows:
        if _stored_sha256(r["code"], r["ext"]) != db.jload(r["entry_json"], {}).get("file_sha256"):
            bad += 1
    return {"checked": len(rows), "mismatched": bad}


def _full(t) -> dict:
    checks = db.jload(t["checks"], [])
    ctx = db.jload(t["context"], {})
    facts = db.jload(t["facts"], {})
    link = db.q1("SELECT slug, title, place_label FROM links WHERE id=?", (t["link_id"],)) if t["link_id"] else None
    parent = db.q1("SELECT code, verdict FROM tips WHERE id=?", (t["parent_tip_id"],)) if t["parent_tip_id"] else None
    child = db.q1("SELECT code, verdict FROM tips WHERE id=?", (t["superseded_by"],)) if t["superseded_by"] else None
    req = db.q1("SELECT token, message, created_at, fulfilled_tip_id FROM requests WHERE tip_id=? ORDER BY id DESC LIMIT 1",
                (t["id"],))
    audit = [dict(a) for a in db.q("SELECT at, actor, action, note FROM audit WHERE tip_id=? ORDER BY id", (t["id"],))]
    return {
        "code": t["code"], "public_id": t["public_id"], "receipt_token": t["receipt_token"],
        "received_at": t["received_at"], "method": t["method"], "title": t["title"],
        "description": t["description"], "contact": t["contact"], "filename": t["filename"],
        "mime": t["mime"], "ext": t["ext"], "size": t["size"], "sha256": t["sha256"], "phash": t["phash"],
        "verdict": t["verdict"], "score": t["score"], "status": t["status"], "published": bool(t["published"]),
        "checks": checks, "place": _place(checks, ctx),
        "link": dict(link) if link else None,
        "parent": dict(parent) if parent else None, "child": dict(child) if child else None,
        "request": dict(req) if req else None,
        "ledger": ledger.status_for_tip(t["id"]),
        "credential": bool(t["credential_sha256"]), "credential_sha256": t["credential_sha256"],
        "facts": {k: facts.get(k) for k in ("width", "height", "format", "make", "model", "software", "taken_at",
                                            "gps", "jpeg_quality", "c2pa", "forensics")},
        "ela_image": (FILES_DIR / t["code"] / "ela.jpg").exists(),
        "device": (ctx.get("live") or {}).get("device"),
        "audit": audit, "seed": bool(t["seed"]),
        "v3": ctx.get("v3"),
        "deep": ctx.get("deep") or {"state": "none"},
        "standard": link_standard(dict(db.q1("SELECT standard FROM links WHERE id=?", (t["link_id"],)))
                                  if t["link_id"] else None),
    }


def list_tips(flt: str = "all", limit: int = 200) -> list[dict]:
    where = "WHERE superseded_by IS NULL"
    args: tuple = ()
    if flt in ("verified", "review", "danger"):
        where += " AND verdict=?"
        args = (flt,)
    elif flt == "candidate":
        where += " AND status IN ('candidate','published')"
    rows = db.q(f"SELECT * FROM tips {where} ORDER BY received_at DESC LIMIT ?", args + (limit,))
    out = []
    for t in rows:
        checks = db.jload(t["checks"], [])
        v3 = db.jload(t["context"], {}).get("v3")
        out.append({
            "v3": {"verdict": v3["verdict"], "score": v3["score"],
                   "headline": (v3["decisive"][0]["label"] if v3["decisive"] else None)} if v3 else None,
            "code": t["code"], "received_at": t["received_at"], "title": t["title"],
            "description": t["description"], "verdict": t["verdict"], "score": t["score"],
            "status": t["status"], "method": t["method"], "published": bool(t["published"]),
            "place": _place(checks, db.jload(t["context"], {})),
            "marks": [[r["key"], r["status"]] for r in checks],
            "headline": next((r["title"] for r in checks if r["status"] == "fail"), None),
            "resubmitted": bool(t["parent_tip_id"]),
            "deep": (db.jload(t["context"], {}).get("deep") or {}).get("state", "none"),
            "deep_missed": len((db.jload(t["context"], {}).get("deep") or {}).get("missed") or []),
        })
    return out


def stats() -> dict:
    rows = db.q("SELECT verdict, COUNT(*) AS n FROM tips WHERE superseded_by IS NULL GROUP BY verdict")
    by = {r["verdict"]: r["n"] for r in rows}
    total = sum(by.values())
    cand = db.q1("SELECT COUNT(*) AS n FROM tips WHERE superseded_by IS NULL AND status IN ('candidate','published')")["n"]
    return {"total": total, "verified": by.get("verified", 0), "review": by.get("review", 0),
            "danger": by.get("danger", 0), "candidate": cand}


ANGLE_MSG = ("보내주신 사진을 확인하려고 합니다. 지금 그 자리에서 다른 각도로 한 장 더 찍어 주세요. "
             "아래 링크를 누르면 바로 카메라가 열립니다(저장된 사진은 올릴 수 없습니다).")


def desk_action(code: str, action: str, message: str | None = None, actor: str = "데스크",
                kind: str | None = None, on_done=None) -> dict:
    t = db.q1("SELECT * FROM tips WHERE code=?", (code,))
    if not t:
        raise IntakeError("제보를 찾을 수 없습니다.")
    at = now().isoformat()
    extra: dict[str, Any] = {}
    ctx = db.jload(t["context"], {})
    standard = link_standard(dict(db.q1("SELECT standard FROM links WHERE id=?", (t["link_id"],)))
                             if t["link_id"] else None)
    deep_later = False
    if action == "candidate":
        if t["verdict"] == "danger":
            raise IntakeError("위험 항목이 있는 제보는 보도 후보로 지정할 수 없습니다.")
        if (ctx.get("v3") or {}).get("verdict") == "위험 의심":
            raise IntakeError("위험 의심 제보는 보도 후보로 지정할 수 없습니다. 원본을 요청해 주세요.")
        if standard == "정밀":
            why = _precise_ready(t, ctx)
            if why:
                raise IntakeError(why)
        deep_later = (ctx.get("deep") or {}).get("state") not in ("running", "done") and not t["seed"]
        db.ex("UPDATE tips SET status='candidate', decided_at=? WHERE id=?", (at, t["id"]))
        note = f"보도 후보 지정({standard} 기준)" + (" · 깊은 확인은 이어서 진행" if deep_later else "")
    elif action == "deep":
        if (ctx.get("deep") or {}).get("state") in ("running", "done"):
            raise IntakeError("깊은 확인이 이미 진행 중이거나 끝났습니다.")
        deep_later = True
        note = "깊은 확인 요청"
    elif action == "request":
        if t["verdict"] == "verified":
            raise IntakeError("이미 원본이 확인된 제보입니다.")
        token = secrets.token_urlsafe(12)
        kind = "angle" if kind == "angle" else "original"
        default = ANGLE_MSG if kind == "angle" else "보내주신 사진의 원본을 확인하고 싶습니다. 링크에서 다시 촬영하거나 원본 파일을 올려 주세요."
        msg = (message or default).strip()
        db.ex("INSERT INTO requests(tip_id, token, message, created_at, kind) VALUES (?,?,?,?,?)",
              (t["id"], token, msg, at, kind))
        db.ex("UPDATE tips SET status='requested', decided_at=? WHERE id=?", (at, t["id"]))
        extra["request_path"] = f"/r/{token}"
        note = "현장 추가 촬영 요청 전송(다른 각도)" if kind == "angle" else "원본 요청 전송"
    elif action == "flag":
        label = message or f"{t['title']} 제보 중 위험 판정({code})"
        kf = registry.register_fake(t["phash"], label, "데스크 등록", t["id"])
        ctx = db.jload(t["context"], {})
        ctx["duplicates"] = registry.find_matches(t["phash"], t["sha256"])
        results = C.run_checks(db.jload(t["facts"], {}), ctx)
        # v3 보관소에도 가짜로 올려 다른 제보·재유포를 걸러 낸다
        orig = FILES_DIR / code / f"original.{t['ext']}"
        if orig.exists():
            a = V3Archive(V3_ARCHIVE)
            try:
                a.add(orig.read_bytes(), kind="fake", first_seen=at, label=label, source=f"데스크 등록 {kf}",
                      sha256=t["sha256"], store_file=False)
            finally:
                a.close()
        v3 = ctx.get("v3")
        if v3:
            v3["verdict"], v3["score"] = "위험", min(v3["score"], 20)
            v3["decisive"] = [{"code": "desk_flag", "label": "데스크가 위험으로 표시", "detail": label}] + v3["decisive"]
            v3["next_actions"] = ["보도 보류", "가짜 목록 등록 완료"]
        db.ex("UPDATE tips SET status='flagged', published=0, decided_at=?, context=?, checks=?, verdict=?, score=? WHERE id=?",
              (at, db.jdump(ctx), db.jdump(results), "danger" if v3 else C.verdict(results),
               round(v3["score"]) if v3 else C.score(results)[0], t["id"]))
        extra["registry_code"] = kf
        note = f"위험 표시 · 가짜 목록 등록({kf})"
    elif action == "publish":
        if t["verdict"] != "verified":
            raise IntakeError("원본 확인된 제보만 배지를 발급할 수 있습니다.")
        if standard == "정밀":   # 후보 지정과 같은 기준을 배지 발급에도 건다
            why = _precise_ready(t, ctx)
            if why:
                raise IntakeError(why)
        db.ex("UPDATE tips SET status='published', published=1, decided_at=? WHERE id=?", (at, t["id"]))
        note = "보도 · 원본 확인 배지 발급"
    elif action == "reset":
        db.ex("UPDATE tips SET status='new', published=0 WHERE id=?", (t["id"],))
        note = "결정 취소"
    else:
        raise IntakeError("알 수 없는 동작입니다.")
    db.ex("INSERT INTO audit(tip_id, at, actor, action, note) VALUES (?,?,?,?,?)", (t["id"], at, actor, action, note))
    if deep_later:
        schedule_deep(code, "속보 보도 후보 뒤 이어서" if action == "candidate" else "데스크 요청", on_done)
    tip = get_tip(code)
    tip.update(extra)
    return tip


def verify_upload(data: bytes, filename: str | None) -> dict:
    """Public verification: exact hash of the received original, or near-duplicate (modified copy)."""
    from .engine.extract import sha256_hex
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise IntakeError("사진 파일은 8MB 이하로 올려 주세요.")
    try:
        facts = extract_facts(data, filename)
    except Exception:
        raise IntakeError("사진 파일만 확인할 수 있습니다.")
    sha = sha256_hex(data)
    m = c2pa_svc.read_manifest(data, facts["mime"])
    t = db.q1("SELECT * FROM tips WHERE sha256=?", (sha,))
    how = "exact" if t else None
    near = None
    if not t:
        best = None
        for row in db.q("SELECT code, phash FROM tips"):
            dd = registry._dist(facts["phash"], row["phash"])
            if dd <= registry.THRESHOLD and (best is None or dd < best[0]):
                best = (dd, row["code"])
        if best:
            t = db.q1("SELECT * FROM tips WHERE code=?", (best[1],))
            how, near = "similar", best[0]
    fakes = [x for x in registry.find_matches(facts["phash"], sha) if x["kind"] == "known_fake"]
    res: dict[str, Any] = {"match": how, "distance": near, "c2pa": {k: m.get(k) for k in
                           ("present", "state", "signer", "generator", "ai_generated", "capture")},
                           "known_fake": fakes[0] if fakes else None, "sha256": sha}
    if t:
        res["tip"] = public_cert(t["public_id"])
    return res


def public_cert(public_id: str) -> dict | None:
    t = db.q1("SELECT * FROM tips WHERE public_id=?", (public_id,))
    if not t:
        return None
    full = _full(t)
    show = bool(t["published"])
    led = full["ledger"] or {}
    return {
        "public_id": t["public_id"], "code": t["code"], "received_at": t["received_at"],
        "verdict": t["verdict"], "published": show, "title": t["title"] if show else None,
        "checks": [{"key": r["key"], "label": r["label"], "status": r["status"], "title": r["title"]}
                   for r in full["checks"]] if show else None,
        "sha256": t["sha256"], "credential_sha256": t["credential_sha256"],
        "ledger": {"seq": led.get("seq"), "entry_hash": led.get("entry_hash"), "ots": led.get("ots")},
        "integrity": integrity(t),
        "preview": f"/files/{t['code']}/preview.jpg" if show else None,
    }
