"""Adobe TrustMark reader (open-source watermark used for C2PA soft binding).

A TrustMark mark carries an identifier that lets a verifier look up a C2PA
manifest after the embedded manifest was stripped. Finding one therefore says
"this file once carried Content Credentials", not "this file is AI" or "real".
"""
from __future__ import annotations

import os
import threading
from typing import Any

from PIL import Image

_lock = threading.Lock()
_tm = None
_err: str | None = None


def enabled() -> bool:
    return os.environ.get("ANCHORSHOT_TRUSTMARK", "1") != "0"


def _load():
    global _tm, _err
    with _lock:
        if _tm is None and _err is None:
            try:
                from trustmark import TrustMark
                _tm = TrustMark(verbose=False, model_type="Q", loadRemover=False)
            except Exception as e:  # 선택 의존성이라 설치·모델이 없으면 미검사로 남긴다
                _err = type(e).__name__
    return _tm


def read(img: Image.Image) -> dict[str, Any]:
    if not enabled():
        return {"checked": False, "reason": "disabled"}
    tm = _load()
    if tm is None:
        return {"checked": False, "reason": _err or "unavailable"}
    try:
        secret, present, schema = tm.decode(img.convert("RGB"), MODE="binary")
    except Exception as e:
        return {"checked": False, "reason": type(e).__name__}
    if not present:
        return {"checked": True, "found": False}
    bits = "".join(ch for ch in str(secret) if ch in "01")
    ident = f"{int(bits, 2):x}" if bits else None
    return {"checked": True, "found": True, "schema": int(schema), "id": ident}
