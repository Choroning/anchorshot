"""S0 접수 기록: 받은 파일의 지문과 시각을 해시 체인(JSON Lines)으로 남긴다.
OpenTimestamps 제출은 기존 앵커샷 ledger.py에 있고 여기에는 아직 옮기지 않았다."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _canon(e: dict) -> str:
    return json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def append(path: Path, entry: dict[str, Any]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = "0" * 64
    seq = 0
    if path.exists():
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if lines:
            last = json.loads(lines[-1])
            prev, seq = last["hash"], last["seq"] + 1
    body = {"seq": seq, "prev": prev, **entry}
    rec = {**body, "hash": hashlib.sha256(_canon(body).encode()).hexdigest()}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def verify(path: Path) -> bool:
    prev = "0" * 64
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        h = rec.pop("hash")
        if rec["prev"] != prev or hashlib.sha256(_canon(rec).encode()).hexdigest() != h:
            return False
        prev = h
    return True
