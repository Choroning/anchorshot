"""AnchorShot web app (FastAPI)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import math
import re
import secrets
from datetime import datetime
from typing import Any

import qrcode
import qrcode.image.svg
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import db, ledger, service, config, security
from .config import DESK_PASSCODE, FILES_DIR, KST, PUBLIC_BASE_URL, WEB_DIR
from .pki import ensure_pki

app = FastAPI(title="앵커샷 AnchorShot", version="1.0")
app.add_middleware(security.SecurityMiddleware)
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

_SECRET = hashlib.sha256(("anchorshot-desk:" + DESK_PASSCODE).encode()).hexdigest()
_DESK_COOKIE = "ol_desk"
_loop: asyncio.AbstractEventLoop | None = None
_subscribers: set[asyncio.Queue] = set()


@app.on_event("startup")
async def _startup() -> None:
    global _loop
    _loop = asyncio.get_running_loop()
    security.validate_settings()
    ensure_pki()
    db.conn()
    if config.PUBLIC_MODE:
        db.ex("INSERT OR IGNORE INTO links(slug,title,description,created_at) VALUES (?,?,?,?)",
              ("jebo", "앵커샷 사진 제보 체험", "개인정보가 없는 시연용 사진을 보내 주세요.", datetime.now(KST).isoformat()))


# ── helpers ───────────────────────────────────────────────────────────────
def page(name: str) -> HTMLResponse:
    return HTMLResponse((WEB_DIR / "pages" / name).read_text(encoding="utf-8"))


def _desk_token() -> str:
    if config.PUBLIC_MODE:
        return security.issue_session("desk")
    return hmac.new(_SECRET.encode(), b"desk", hashlib.sha256).hexdigest()


def is_desk(request: Request) -> bool:
    if config.PUBLIC_MODE:
        return security.valid_session(request.cookies.get(_DESK_COOKIE, ""), "desk")
    return hmac.compare_digest(request.cookies.get(_DESK_COOKIE, ""), _desk_token())


def require_desk(request: Request) -> None:
    if not is_desk(request):
        raise HTTPException(401, "데스크 로그인이 필요합니다.")


def publish(event: dict) -> None:
    """Thread-safe broadcast to SSE subscribers."""
    if _loop is None:
        return
    def _put():
        for qd in list(_subscribers):
            qd.put_nowait(event)
    _loop.call_soon_threadsafe(_put)


def err(e: Exception, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": str(e)}, status_code=status)


def link_by_slug(slug: str) -> dict | None:
    r = db.q1("SELECT * FROM links WHERE slug=? AND active=1", (slug,))
    return dict(r) if r else None


# ── pages ─────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
def index():
    if config.PUBLIC_MODE:
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/t/jebo", 303)
    return page("index.html")


@app.get("/demo", response_class=HTMLResponse)
def demo_page():
    return page("demo.html")


@app.post("/api/demo/login")
async def demo_login(request: Request):
    body = await request.json()
    supplied = str(body.get("code", "")).encode()
    if not config.INVITE_CODE or not hmac.compare_digest(supplied, config.INVITE_CODE.encode()):
        return err(Exception("초대코드가 올바르지 않습니다."), 401)
    response = JSONResponse({"ok": True})
    response.set_cookie(security.DEMO_COOKIE, security.issue_session("demo"),
                        httponly=True, secure=config.PUBLIC_MODE, samesite="strict", max_age=security.SESSION_SECONDS)
    return response


async def read_photo(file: UploadFile) -> bytes:
    parts, size = [], 0
    while chunk := await file.read(65536):
        size += len(chunk)
        if size > config.MAX_UPLOAD_BYTES:
            raise HTTPException(413, "사진은 8MB 이하로 올려 주세요.")
        parts.append(chunk)
    return b"".join(parts)


@app.get("/t/{slug}", response_class=HTMLResponse)
def intake_page(slug: str):
    return page("intake.html")


@app.get("/r/{token}", response_class=HTMLResponse)
def request_page(token: str):
    return page("intake.html")


@app.get("/receipt/{token}", response_class=HTMLResponse)
def receipt_page(token: str):
    return page("receipt.html")


@app.get("/desk", response_class=HTMLResponse)
def desk_page():
    return page("desk.html")


@app.get("/desk/links", response_class=HTMLResponse)
def links_page():
    return page("links.html")


@app.get("/verify", response_class=HTMLResponse)
def verify_page():
    return page("verify.html")


@app.get("/v/{public_id}", response_class=HTMLResponse)
def cert_page(public_id: str):
    return page("cert.html")


# ── public API ────────────────────────────────────────────────────────────
@app.get("/api/config")
def api_config():
    return {"base_url": PUBLIC_BASE_URL}


@app.get("/api/links/{slug}")
def api_link(slug: str):
    link = link_by_slug(slug)
    if not link:
        return err(Exception("유효하지 않은 제보 링크입니다."), 404)
    return {k: link[k] for k in ("slug", "title", "description", "place_label", "started_at")}


@app.get("/api/requests/{token}")
def api_request(token: str):
    r = db.q1("SELECT r.*, t.code, t.title, t.received_at AS tip_received FROM requests r JOIN tips t ON t.id=r.tip_id "
              "WHERE r.token=?", (token,))
    if not r:
        return err(Exception("유효하지 않은 요청 링크입니다."), 404)
    return {"message": r["message"], "code": r["code"], "title": r["title"], "created_at": r["created_at"],
            "fulfilled": bool(r["fulfilled_tip_id"]), "tip_received": r["tip_received"],
            "kind": r["kind"] or "original"}


@app.post("/api/live/nonce")
def api_live_nonce():
    return service.issue_live_nonce()


@app.post("/api/tips")
async def api_create_tip(
    request: Request,
    file: UploadFile = File(...),
    slug: str | None = Form(None),
    method: str = Form("upload"),
    nonce: str | None = Form(None),
    lat: float | None = Form(None),
    lng: float | None = Form(None),
    accuracy: float | None = Form(None),
    description: str | None = Form(None),
    contact: str | None = Form(None),
    request_token: str | None = Form(None),
):
    data = await read_photo(file)
    link = link_by_slug(slug) if slug else None
    if slug and not link:
        return err(Exception("유효하지 않은 제보 링크입니다."), 404)
    loc = {"lat": lat, "lng": lng, "accuracy": accuracy} if lat is not None and lng is not None else None
    if loc and (not math.isfinite(lat) or not math.isfinite(lng) or not -90 <= lat <= 90 or not -180 <= lng <= 180):
        return err(Exception("위치 정보가 올바르지 않습니다."))
    if not security.processing.acquire(blocking=False):
        return err(Exception("사진을 처리 중입니다. 잠시 후 다시 시도해 주세요."), 429)
    try:
        tip = await run_in_threadpool(
            service.process_intake, data, file.filename, link=link, method=method, live_nonce=nonce,
            device_location=loc, description=description, contact=contact, request_token=request_token,
            user_agent=request.headers.get("user-agent"),
            on_ledger=lambda code: publish({"type": "updated", "code": code}),
        )
    except service.IntakeError as e:
        return err(e)
    finally:
        security.processing.release()
    publish({"type": "new", "code": tip["code"]})
    if tip.get("parent"):
        publish({"type": "updated", "code": tip["parent"]["code"]})
    return {"code": tip["code"], "receipt_token": tip["receipt_token"]}


@app.get("/api/receipt/{token}")
def api_receipt(token: str):
    t = db.q1("SELECT code FROM tips WHERE receipt_token=?", (token,))
    if not t:
        return err(Exception("접수증을 찾을 수 없습니다."), 404)
    tip = service.get_tip(t["code"])
    req = tip.get("request")
    return {
        "code": tip["code"], "received_at": tip["received_at"], "title": tip["title"], "method": tip["method"],
        "sha256": tip["sha256"], "ledger": tip["ledger"], "credential": tip["credential"],
        "status": tip["status"], "public_id": tip["public_id"],
        "request": {"path": f"/r/{req['token']}", "message": req["message"], "created_at": req["created_at"]}
        if req and not req["fulfilled_tip_id"] else None,
        "published": tip["published"],
    }


@app.post("/api/receipt/{token}/note")
async def api_receipt_note(token: str, request: Request):
    """Reporter adds a description/contact after a live capture was already received."""
    t = db.q1("SELECT id, code FROM tips WHERE receipt_token=?", (token,))
    if not t:
        return err(Exception("접수증을 찾을 수 없습니다."), 404)
    b = await request.json()
    desc = str(b.get("description", "")).strip()[:1000]
    contact = str(b.get("contact", "")).strip()[:100]
    db.ex("UPDATE tips SET description=CASE WHEN ?<>'' THEN ? ELSE description END, "
          "contact=CASE WHEN ?<>'' THEN ? ELSE contact END WHERE id=?", (desc, desc, contact, contact, t["id"]))
    publish({"type": "updated", "code": t["code"]})
    return {"ok": True}


@app.post("/api/verify")
async def api_verify(file: UploadFile = File(...)):
    data = await read_photo(file)
    if not security.processing.acquire(blocking=False):
        return err(Exception("사진을 처리 중입니다. 잠시 후 다시 시도해 주세요."), 429)
    try:
        return await run_in_threadpool(service.verify_upload, data, file.filename)
    except service.IntakeError as e:
        return err(e)
    finally:
        security.processing.release()


@app.get("/api/cert/{public_id}")
def api_cert(public_id: str):
    c = service.public_cert(public_id)
    if not c:
        return err(Exception("등록된 원본이 없습니다."), 404)
    return c


@app.get("/api/ledger/verify")
def api_ledger_verify():
    chain = ledger.verify_chain()
    files = service.verify_stored_files()
    return {**chain, "ok": chain["ok"] and files["mismatched"] == 0, "files": files}


@app.get("/api/ledger/recent")
def api_ledger_recent(limit: int = 8):
    rows = db.q("SELECT l.seq, l.entry_hash, l.prev_hash, l.ots_status, l.created_at, t.code FROM ledger l "
                "LEFT JOIN tips t ON t.id=l.tip_id ORDER BY l.seq DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


@app.post("/api/leads")
async def api_leads(request: Request):
    body = await request.json()
    db.ex("INSERT INTO leads(org, name, email, plan, message, created_at) VALUES (?,?,?,?,?,?)",
          tuple(str(body.get(k, ""))[:300] for k in ("org", "name", "email", "plan", "message"))
          + (datetime.now(KST).isoformat(),))
    return {"ok": True}


@app.get("/qr.svg")
def qr_svg(data: str):
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.get("/badge/{public_id}.svg")
def badge(public_id: str):
    t = db.q1("SELECT received_at, verdict, published FROM tips WHERE public_id=?", (public_id,))
    ok = bool(t and t["published"] and t["verdict"] == "verified")
    date = t["received_at"][:10].replace("-", ".") if t else ""
    color, label = ("#0F8A5F", f"원본 확인 · {date}") if ok else ("#6B7280", "원본 미확인")
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="232" height="36" viewBox="0 0 232 36" role="img" aria-label="{label}">
<rect width="232" height="36" rx="8" fill="#141B24"/><rect x="2" y="2" width="32" height="32" rx="6" fill="{color}"/>
<path d="M9 13v-3h3M25 10h3v3M28 23v3h-3M12 26H9v-3" stroke="#fff" stroke-width="2" fill="none" stroke-linecap="round"/>
<path d="M13.5 18.5l3 3 6-6.5" stroke="#fff" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
<text x="44" y="15" font-family="Pretendard,'Malgun Gothic',sans-serif" font-size="10" fill="#9AA4B2">앵커샷 AnchorShot</text>
<text x="44" y="28" font-family="Pretendard,'Malgun Gothic',sans-serif" font-size="12.5" font-weight="700" fill="#fff">{label}</text></svg>"""
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})


# ── files ─────────────────────────────────────────────────────────────────
_FILE_RE = re.compile(r"^(thumb\.jpg|preview\.jpg|ela\.jpg|original\.\w+|credential\.\w+|proof\.ots|entry\.json)$")


@app.get("/files/{code}/{name}")
def files(code: str, name: str, request: Request):
    if not re.match(r"^T-\d{4,}$", code) or not _FILE_RE.match(name):
        raise HTTPException(404)
    t = db.q1("SELECT id, published, ext, receipt_token FROM tips WHERE code=?", (code,))
    if not t:
        raise HTTPException(404)
    if name in ("proof.ots", "entry.json"):
        own_receipt = hmac.compare_digest(request.query_params.get("receipt", "").encode(), t["receipt_token"].encode())
        if not (is_desk(request) or t["published"] or own_receipt):
            raise HTTPException(401)
        r = db.q1("SELECT entry_json, ots_proof FROM ledger WHERE tip_id=?", (t["id"],))
        if not r:
            raise HTTPException(404)
        if name == "entry.json":
            return Response(r["entry_json"].encode("utf-8"), media_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="{code}-entry.json"'})
        if not r["ots_proof"]:
            raise HTTPException(404, "타임스탬프 증명이 아직 없습니다.")
        return Response(r["ots_proof"], media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{code}-entry.json.ots"'})
    public_ok = name == "preview.jpg" and t["published"]
    if not (is_desk(request) or public_ok):
        raise HTTPException(401)
    path = FILES_DIR / code / name
    if not path.exists():
        raise HTTPException(404)
    headers = {}
    if name.startswith(("original", "credential")):
        headers["Content-Disposition"] = f'attachment; filename="{code}-{name}"'
    return FileResponse(path, headers=headers)


# ── desk API ──────────────────────────────────────────────────────────────
@app.post("/api/desk/login")
async def desk_login(request: Request):
    body = await request.json()
    if not hmac.compare_digest(str(body.get("passcode", "")).encode(), config.DESK_PASSCODE.encode()):
        return err(Exception("코드가 올바르지 않습니다."), 401)
    resp = JSONResponse({"ok": True})
    resp.set_cookie(_DESK_COOKIE, _desk_token(), httponly=True, secure=config.PUBLIC_MODE,
                    samesite="strict", max_age=security.SESSION_SECONDS)
    return resp


@app.post("/api/desk/logout")
def desk_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(_DESK_COOKIE)
    return resp


@app.get("/api/desk/me")
def desk_me(request: Request):
    return {"ok": is_desk(request), "newsroom": "한빛일보 제보팀 (시연용 가상 언론사)"}


@app.get("/api/desk/tips")
def desk_tips(request: Request, filter: str = "all"):
    require_desk(request)
    return {"stats": service.stats(), "tips": service.list_tips(filter)}


@app.get("/api/desk/tips/{code}")
def desk_tip(code: str, request: Request):
    require_desk(request)
    t = service.get_tip(code)
    if not t:
        raise HTTPException(404)
    return t


@app.post("/api/desk/tips/{code}/action")
async def desk_tip_action(code: str, request: Request):
    require_desk(request)
    body = await request.json()
    try:
        tip = service.desk_action(code, body.get("action", ""), body.get("message"), kind=body.get("kind"),
                                  on_done=lambda c: publish({"type": "updated", "code": c}))
    except service.IntakeError as e:
        return err(e)
    publish({"type": "updated", "code": code})
    return tip


@app.get("/api/desk/links")
def desk_links(request: Request):
    require_desk(request)
    rows = db.q("SELECT l.*, (SELECT COUNT(*) FROM tips t WHERE t.link_id=l.id) AS tips FROM links l ORDER BY id DESC")
    return [dict(r) for r in rows]


@app.post("/api/desk/links")
async def desk_create_link(request: Request):
    require_desk(request)
    b = await request.json()
    title = str(b.get("title", "")).strip()
    if not title:
        return err(Exception("사건 이름을 입력해 주세요."))
    slug = str(b.get("slug") or "").strip() or secrets.token_urlsafe(5).lower().replace("_", "x").replace("-", "y")
    if not re.match(r"^[a-z0-9\-]{3,40}$", slug):
        return err(Exception("링크 주소는 영문 소문자·숫자·하이픈 3~40자입니다."))
    if db.q1("SELECT 1 FROM links WHERE slug=?", (slug,)):
        return err(Exception("이미 있는 링크 주소입니다."))
    def num(k):
        v = b.get(k)
        return float(v) if v not in (None, "") else None
    standard = b.get("standard") or "속보"
    if standard not in service.STANDARDS:
        return err(Exception("확인 기준은 속보 또는 정밀입니다."))
    db.ex("INSERT INTO links(slug, title, description, lat, lng, radius_km, place_label, started_at, created_at, "
          "standard) VALUES (?,?,?,?,?,?,?,?,?,?)",
          (slug, title, str(b.get("description", ""))[:500], num("lat"), num("lng"), num("radius_km") or 5,
           str(b.get("place_label", ""))[:60], b.get("started_at") or None, datetime.now(KST).isoformat(), standard))
    return dict(db.q1("SELECT * FROM links WHERE slug=?", (slug,)))


@app.get("/api/desk/stream")
async def desk_stream(request: Request):
    require_desk(request)
    qd: asyncio.Queue = asyncio.Queue()
    _subscribers.add(qd)

    async def gen():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(qd.get(), timeout=15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            _subscribers.discard(qd)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    if config.PUBLIC_MODE:
        return {"ok": True}
    return {"ok": True, "ledger": ledger.verify_chain()}
