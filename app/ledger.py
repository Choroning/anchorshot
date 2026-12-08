"""Tamper-evident intake ledger ("박제").

Each intake appends an entry whose hash commits to the previous entry's hash.
The newest entry hash (the chain head) is submitted to OpenTimestamps
calendars, which aggregate it into a Bitcoin transaction. Anchoring the head
also anchors every earlier entry, so the marginal cost per tip is ~0.

Downloadable proof = the canonical entry JSON plus a standard detached `.ots`
file for it, verifiable with the official `ots` client.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime

import httpx

from . import db
from .config import KST, OTS_CALENDARS, OTS_ENABLED

GENESIS = "0" * 64
OTS_MAGIC = b"\x00OpenTimestamps\x00\x00Proof\x00\xbf\x89\xe2\xe8\x84\xe8\x92\x94"
OP_SHA256 = b"\x08"


def canonical(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def entry_hash(entry_json: str) -> str:
    return hashlib.sha256(entry_json.encode("utf-8")).hexdigest()


def append(c, tip_id: int, tip_code: str, file_sha256: str, received_at: str) -> dict:
    """Append inside an open transaction `c`. Returns ledger row dict."""
    last = c.execute("SELECT seq, entry_hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
    seq = (last["seq"] + 1) if last else 1
    prev = last["entry_hash"] if last else GENESIS
    entry = {"v": 1, "seq": seq, "prev": prev, "tip": tip_code,
             "file_sha256": file_sha256, "received_at": received_at}
    ej = canonical(entry)
    eh = entry_hash(ej)
    c.execute(
        "INSERT INTO ledger(seq, tip_id, entry_json, entry_hash, prev_hash, ots_status, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (seq, tip_id, ej, eh, prev, "pending" if OTS_ENABLED else "disabled",
         datetime.now(KST).isoformat()),
    )
    return {"seq": seq, "entry_hash": eh, "prev": prev, "ots": "pending" if OTS_ENABLED else "disabled"}


def verify_chain() -> dict:
    rows = db.q("SELECT seq, entry_json, entry_hash, prev_hash FROM ledger ORDER BY seq")
    prev = GENESIS
    for r in rows:
        e = json.loads(r["entry_json"])
        if e["prev"] != prev or r["prev_hash"] != prev:
            return {"ok": False, "length": len(rows), "broken_at": r["seq"], "reason": "prev 불일치"}
        if entry_hash(r["entry_json"]) != r["entry_hash"]:
            return {"ok": False, "length": len(rows), "broken_at": r["seq"], "reason": "해시 불일치"}
        prev = r["entry_hash"]
    return {"ok": True, "length": len(rows), "head": prev}


def verify_tip(tip_id: int, stored_sha256: str | None) -> dict | None:
    """Re-check one intake: entry hash, chain, and the stored original against the entry's file hash."""
    r = db.q1("SELECT seq, entry_json, entry_hash FROM ledger WHERE tip_id=?", (tip_id,))
    if not r:
        return None
    e = json.loads(r["entry_json"])
    entry_ok = entry_hash(r["entry_json"]) == r["entry_hash"]
    file_ok = stored_sha256 is not None and stored_sha256 == e.get("file_sha256")
    chain_ok = verify_chain()["ok"]
    return {"ok": entry_ok and file_ok and chain_ok, "entry": entry_ok, "file": file_ok,
            "chain": chain_ok, "seq": r["seq"]}


def _submit(seq: int, digest_hex: str) -> None:
    digest = bytes.fromhex(digest_hex)
    proofs, used = [], []
    for cal in OTS_CALENDARS:
        try:
            r = httpx.post(f"{cal}/digest", content=digest, timeout=8,
                           headers={"Accept": "application/vnd.opentimestamps.v1",
                                    "User-Agent": "AnchorShot/1.0"})
            if r.status_code == 200 and r.content:
                proofs.append(r.content)
                used.append(cal)
        except Exception:
            continue
        if len(proofs) >= 2:
            break
    if proofs:
        # Detached timestamp: magic, version 1, sha256 file-hash op, digest, timestamp.
        # Multiple calendar branches are joined with 0xff fork markers.
        body = b"".join(b"\xff" + p for p in proofs[:-1]) + proofs[-1]
        ots = OTS_MAGIC + b"\x01" + OP_SHA256 + digest + body
        db.ex("UPDATE ledger SET ots_status='submitted', ots_proof=?, ots_calendars=? WHERE seq=?",
              (ots, ",".join(used), seq))
    else:
        db.ex("UPDATE ledger SET ots_status='failed' WHERE seq=?", (seq,))


def anchor_async(seq: int, digest_hex: str, on_done=None) -> None:
    if not OTS_ENABLED:
        return

    def run():
        _submit(seq, digest_hex)
        if on_done:
            try:
                on_done(seq)
            except Exception:
                pass

    threading.Thread(target=run, daemon=True).start()


def status_for_tip(tip_id: int) -> dict | None:
    r = db.q1("SELECT seq, entry_hash, prev_hash, ots_status, ots_calendars, created_at FROM ledger WHERE tip_id=?",
              (tip_id,))
    if not r:
        return None
    return {"seq": r["seq"], "entry_hash": r["entry_hash"], "prev": r["prev_hash"],
            "ots": r["ots_status"], "calendars": r["ots_calendars"], "at": r["created_at"]}
