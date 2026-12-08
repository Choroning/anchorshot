"""Duplicate detection and the shared known-fake registry (perceptual hashes).

A linear scan is fine at newsroom scale (thousands/day); at platform scale this
becomes a BK-tree / multi-index hashing lookup with the same interface.
"""
from __future__ import annotations

from datetime import datetime

import imagehash

from . import db
from .config import KST

THRESHOLD = 10  # of 64 bits


def _dist(a: str, b: str) -> int:
    return int(imagehash.hex_to_hash(a) - imagehash.hex_to_hash(b))


def find_matches(phash: str, sha256: str, exclude_tip_ids: tuple[int, ...] = ()) -> list[dict]:
    out: list[dict] = []
    for k in db.q("SELECT code, phash, label, reports FROM known_fakes"):
        d = _dist(phash, k["phash"])
        if d <= THRESHOLD:
            label = k["label"] + (f" · {k['reports']}개 언론사 신고" if k["reports"] and k["reports"] > 1 else "")
            out.append({"kind": "known_fake", "distance": d, "ref": k["code"], "label": label})
    for t in db.q("SELECT id, code, phash, sha256, received_at FROM tips WHERE phash IS NOT NULL"):
        if t["id"] in exclude_tip_ids:
            continue
        if t["sha256"] == sha256:
            out.append({"kind": "same_file", "distance": 0, "ref": t["code"], "label": f"#{t['code']}"})
            continue
        d = _dist(phash, t["phash"])
        if d <= THRESHOLD:
            out.append({"kind": "tip", "distance": d, "ref": t["code"], "label": f"#{t['code']}"})
    return out


def register_fake(phash: str, label: str, source: str, tip_id: int | None = None) -> str:
    existing = db.q("SELECT id, code, phash FROM known_fakes")
    for k in existing:
        if _dist(phash, k["phash"]) <= 4:
            db.ex("UPDATE known_fakes SET reports = reports + 1 WHERE id=?", (k["id"],))
            return k["code"]
    n = (db.q1("SELECT COUNT(*) AS n FROM known_fakes")["n"] or 0) + 1
    code = f"KF-{n:04d}"
    db.ex("INSERT INTO known_fakes(code, phash, label, source, registered_at, tip_id) VALUES (?,?,?,?,?,?)",
          (code, phash, label, source, datetime.now(KST).isoformat(), tip_id))
    return code
