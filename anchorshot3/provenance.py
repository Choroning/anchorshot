"""S2 출처 표시 판독: C2PA, XMP·IPTC 소스 유형, PNG 텍스트, 공개 워터마크, 선택 API(TrustMark, OpenAI 출처 확인).

C2PA 판정 규칙(활성 기록이 촬영 1건일 때만 원본, com.adobe.inference)은 11주차 역공학으로 가져온
기존 앵커샷 c2pa_svc.py를 그대로 옮겼다. 시연용 자체 인증서 경로는 뺐다.
"""
from __future__ import annotations

import io
import json
import os
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

try:
    import c2pa
except Exception:  # pragma: no cover
    c2pa = None

try:
    from imwatermark import WatermarkDecoder
except Exception:  # pragma: no cover
    WatermarkDecoder = None

AI_SOURCE_TYPES = {
    "trainedAlgorithmicMedia", "compositeWithTrainedAlgorithmicMedia",
    "algorithmicMedia", "compositeSynthetic", "trainedAlgorithmicData",
}
CAPTURE_SOURCE_TYPES = {"digitalCapture", "computationalCapture", "compositeCapture"}
EDIT_ACTIONS = {
    "c2pa.edited", "c2pa.filtered", "c2pa.cropped", "c2pa.color_adjustments", "c2pa.resized",
    "c2pa.drawing", "c2pa.orientation", "c2pa.placed", "c2pa.removed", "c2pa.edited.metadata",
}
# PNG 텍스트 청크에 생성 도구가 남기는 흔적(키 이름)
PNG_AI_KEYS = {"parameters", "prompt", "workflow", "sd-metadata", "invokeai_metadata", "Dream"}

TRUST_DIR = Path(__file__).resolve().parent / "trust"
TRUST_FILES = {"official": TRUST_DIR / "C2PA-TRUST-LIST.pem", "interim": TRUST_DIR / "C2PA-INTERIM-TRUST-LIST.pem"}


_EXTRA_ANCHORS = ""  # 시연 앱의 데모 인증서처럼 공식 목록 밖 앵커. 신뢰 등급은 'demo'로 따로 표시한다


def set_extra_trust_anchors(pem: str) -> None:
    global _EXTRA_ANCHORS
    _EXTRA_ANCHORS = pem or ""
    _context.cache_clear()


def _anchors(tier: str) -> str:
    if tier == "demo":
        return _EXTRA_ANCHORS
    p = TRUST_FILES[tier]
    return p.read_text(encoding="ascii") if p.exists() else ""


@lru_cache(maxsize=4)
def _context(tier: str = "all"):
    pem = "".join(_anchors(t) for t in ("official", "interim", "demo")) if tier == "all" else _anchors(tier)
    settings = c2pa.Settings.from_json(json.dumps({
        "trust": {"trust_anchors": pem},
        "verify": {"verify_trust": True, "remote_manifest_fetch": False,
                   "ocsp_fetch": os.environ.get("ANCHORSHOT_OCSP", "1") != "0"},
        "core": {"allow_redirects": False, "max_decompressed_manifest_size_in_mb": 8},
    }))
    return c2pa.Context(settings)


def _trust_tier(data: bytes, mime: str) -> str | None:
    for tier in ("official", "interim"):
        if not _anchors(tier):
            continue
        try:
            r = c2pa.Reader(mime, io.BytesIO(data), context=_context(tier))
            try:
                if r.get_validation_state() == "Trusted":
                    return tier
            finally:
                r.close()
        except Exception:
            continue
    return "demo" if _EXTRA_ANCHORS else None


def _short(url: str | None) -> str | None:
    return url.rstrip("/").rsplit("/", 1)[-1] if url else None


def _actions(manifest: dict) -> list[dict]:
    out = []
    for a in manifest.get("assertions", []):
        if a.get("label", "").startswith("c2pa.actions"):
            for act in (a.get("data") or {}).get("actions", []):
                agent = act.get("softwareAgent")
                if isinstance(agent, dict):
                    agent = agent.get("name")
                src = act.get("digitalSourceType") or (act.get("parameters") or {}).get("digitalSourceType")
                out.append({"action": act.get("action"), "source_type": _short(src), "agent": agent})
    return out


def _first_actions(manifest: dict) -> dict:
    for a in manifest.get("assertions", []):
        if a.get("label") in ("c2pa.actions", "c2pa.actions.v2"):
            return a.get("data") or {}
    return {}


def _captured_original(manifest: dict) -> bool:
    acts = _first_actions(manifest).get("actions") or []
    if len(acts) != 1 or acts[0].get("action") != "c2pa.created":
        return False
    src = acts[0].get("digitalSourceType") or (acts[0].get("parameters") or {}).get("digitalSourceType") or ""
    return any(t in src for t in CAPTURE_SOURCE_TYPES)


def _inference(manifest: dict) -> bool:
    return bool((_first_actions(manifest).get("metadata") or {}).get("com.adobe.inference"))


def read_c2pa(data: bytes, mime: str) -> dict[str, Any]:
    if c2pa is None:
        return {"present": False, "checked": False, "reason": "c2pa-python 미설치"}
    try:
        reader = c2pa.Reader(mime, io.BytesIO(data), context=_context())
    except Exception as e:
        msg = str(e)
        if "ManifestNotFound" in type(e).__name__ or "ManifestNotFound" in msg or "no JUMBF" in msg:
            return {"present": False, "checked": True}
        return {"present": False, "checked": True, "error": msg[:200]}
    try:
        store = json.loads(reader.json())
        state = reader.get_validation_state() or "Unknown"
        results = reader.get_validation_results() or {}
    finally:
        try:
            reader.close()
        except Exception:
            pass
    manifests = store.get("manifests", {})
    active = manifests.get(store.get("active_manifest"), {})
    sig = active.get("signature_info") or {}
    src_types = {a["source_type"] for m in manifests.values() for a in _actions(m) if a["source_type"]}
    failures = [f.get("code") for f in ((results.get("activeManifest") or {}).get("failure") or [])]
    acts = _actions(active)
    gens = active.get("claim_generator_info") or []
    return {
        "present": True, "checked": True,
        "state": state,  # Trusted | Valid | Invalid
        "trust_tier": _trust_tier(data, mime) if state == "Trusted" else None,
        "signer": sig.get("common_name") or sig.get("issuer"),
        "issuer": sig.get("issuer"),
        "generator": active.get("claim_generator") or ", ".join(
            f"{g.get('name', '')} {g.get('version', '')}".strip() for g in gens if isinstance(g, dict)),
        "source_types": sorted(src_types),
        "ai_generated": bool(src_types & AI_SOURCE_TYPES),
        "ai_inference": _inference(active),
        "captured_original": _captured_original(active),
        "edit_actions": sorted({a["action"] for a in acts if a["action"] in EDIT_ACTIONS}),
        "failures": failures,
        "manifest_count": len(manifests),
    }


# 공개 워터마크(Stable Diffusion 기준 파이프라인의 DWT-DCT 표식). 기존 앵커샷 watermark.py와 같다.
SDXL_BITS = [int(b) for b in bin(0b101100111110110010010000011110111011000110011110)[2:]]
WM_READERS = [
    ("Stable Diffusion XL 기본 워터마크", "bits", 48, SDXL_BITS, 45),
    ("Stable Diffusion 2 기본 워터마크", "bytes", 32, b"SDV2", 0),
    ("Stable Diffusion 1 기본 워터마크", "bytes", 136, b"StableDiffusionV1", 0),
]


def dwtdct_bits(bgr: np.ndarray, lengths, scale: int = 36, block: int = 4) -> dict[int, np.ndarray]:
    """imwatermark EmbedMaxDct.decode(dwtDct)와 같은 비트를 낸다.

    라이브러리는 판독기마다 같은 변환을 다시 하고 4×4 블록을 파이썬 반복문으로 돌아 1,200만 화소에 판독기 하나 약 1.6초가 걸렸다.
    블록 판정(첫 칸을 뺀 최댓값 절댓값의 나머지)은 길이와 무관하므로 한 번 계산해 길이별로 평균만 다르게 낸다.
    """
    import cv2
    import pywt
    row, col = bgr.shape[:2]
    yuv = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV)
    ca1, _ = pywt.dwt2(yuv[:row // 4 * 4, :col // 4 * 4, 1], "haar")   # 기본 scales=[0,36,36]이라 U 채널만 판독한다
    r, c = ca1.shape[0] // block, ca1.shape[1] // block
    blocks = ca1[:r * block, :c * block].reshape(r, block, c, block).swapaxes(1, 2).reshape(r * c, block * block)
    pos = np.argmax(np.abs(blocks[:, 1:]), axis=1) + 1
    val = np.abs(blocks[np.arange(len(blocks)), pos])
    score = ((val % scale) > 0.5 * scale).astype(np.float64)
    idx = np.arange(len(score))
    out = {}
    for n in set(lengths):
        k = idx % n
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = np.bincount(k, weights=score, minlength=n) / np.bincount(k, minlength=n)
        out[n] = mean * 255 > 127
    return out


def read_open_watermark(img: Image.Image) -> dict[str, Any]:
    if WatermarkDecoder is None:
        return {"checked": False, "reason": "invisible-watermark 미설치"}
    w, h = img.size
    if w * h > 16_000_000 or min(w, h) < 256:
        return {"checked": False, "reason": "크기가 판독 범위를 벗어남"}
    bgr = np.array(img.convert("RGB"))[:, :, ::-1].copy()
    bits = dwtdct_bits(bgr, [r[2] for r in WM_READERS])
    for name, kind, length, expect, min_match in WM_READERS:
        if kind == "bits":
            match = sum(int(a) == b for a, b in zip(bits[length], expect))
            if match >= min_match:
                return {"checked": True, "found": name, "match": f"{match}/{length}"}
        elif bytes(np.packbits(bits[length])[:length // 8]) == expect:
            return {"checked": True, "found": name}
    return {"checked": True, "found": None}


_tm_lock = threading.Lock()
_tm: dict[str, Any] = {}
_tm_err: str | None = None


def _tm_models() -> dict[str, Any]:
    # Q는 TrustMark 기본형, P는 Adobe Content Authenticity가 쓰는 형(BCH_4). 형끼리는 서로 판독되지 않는다
    global _tm_err
    with _tm_lock:
        if not _tm and _tm_err is None:
            try:
                from trustmark import TrustMark
                _tm["Q"] = TrustMark(verbose=False, model_type="Q", loadRemover=False)
                _tm["P"] = TrustMark(verbose=False, model_type="P", loadRemover=False,
                                     encoding_type=TrustMark.Encoding.BCH_4)
            except Exception as e:
                _tm_err = type(e).__name__
    return _tm


def read_trustmark(img: Image.Image) -> dict[str, Any]:
    """Adobe TrustMark: 찾으면 '이 파일에 한때 Content Credentials가 붙어 있었다'는 뜻이다. 그 자체는 AI 여부가 아니고,
    soft binding 조회로 지워진 C2PA 기록을 되찾는 열쇠가 된다(recover_manifest)."""
    if os.environ.get("ANCHORSHOT_TRUSTMARK", "1") == "0":
        return {"checked": False, "reason": "꺼짐"}
    models = _tm_models()
    if not models:
        return {"checked": False, "reason": f"trustmark 미설치({_tm_err})"}
    rgb = img.convert("RGB")
    for variant in ("P", "Q"):
        try:
            secret, present, schema = models[variant].decode(rgb, MODE="binary")
        except Exception:
            continue
        if present:
            bits = "".join(ch for ch in str(secret) if ch in "01")
            return {"checked": True, "found": True, "variant": variant, "schema": int(schema), "secret": str(secret),
                    "id": f"{int(bits, 2):x}" if bits else None}
    return {"checked": True, "found": False}


# C2PA soft binding 조회(Adobe Content Authenticity). 메신저·캡처로 C2PA가 지워져도 워터마크·지문으로 기록을 되찾는다
SB_LOOKUP_URL = "https://cai-msb.adobe.io/sbapi/matches/byContent"
SB_FINGERPRINT_ALG = "com.adobe.icn.dense"
SB_WATERMARK_ALG = "com.adobe.trustmark.P"


def _store_summary(store: dict) -> dict[str, Any]:
    manifests = store.get("manifests", {})
    active = manifests.get(store.get("active_manifest"), {})
    src = {a["source_type"] for m in manifests.values() for a in _actions(m) if a["source_type"]}
    sig = active.get("signature_info") or {}
    return {"signer": sig.get("common_name") or sig.get("issuer"), "source_types": sorted(src),
            "ai_generated": bool(src & AI_SOURCE_TYPES), "ai_inference": _inference(active),
            "captured_original": _captured_original(active)}


def recover_manifest(data: bytes, mime: str, tm: dict[str, Any]) -> dict[str, Any]:
    """CAI_SOFTBINDING_API_KEY(Adobe/CAI 담당자에게 받는 키)가 있을 때만 사진을 Adobe로 보낸다."""
    key = os.environ.get("CAI_SOFTBINDING_API_KEY")
    if not key:
        return {"checked": False, "reason": "CAI_SOFTBINDING_API_KEY 없음"}
    import base64
    import httpx
    params = {"alg": SB_FINGERPRINT_ALG}
    if tm.get("found") and tm.get("variant") == "P" and tm.get("secret"):
        params.update(hintAlg=SB_WATERMARK_ALG,
                      hintValue=base64.b64encode(("2*" + tm["secret"]).encode()).decode())
    from .facts import strip_metadata
    clean = strip_metadata(data, mime)   # 워터마크·지문은 픽셀에 있어 메타데이터 없이 조회한다
    if not clean:
        return {"checked": False, "reason": "메타데이터를 떼지 못해 보내지 않음"}
    try:
        r = httpx.post(SB_LOOKUP_URL, params=params, content=clean[0],
                       headers={"x-api-key": key, "content-type": clean[1]}, timeout=20)
        r.raise_for_status()
        matches = r.json().get("matches") or []
    except Exception as e:
        return {"checked": False, "reason": f"조회 실패({type(e).__name__})"}
    if not matches:
        return {"checked": True, "found": False, "by": "watermark" if "hintValue" in params else "fingerprint"}
    m = matches[0]
    url = (m.get("endpoint") or "https://cai-manifests.adobe.com/").rstrip("/") + "/manifests/" + m["manifestId"]
    try:
        store_bytes = httpx.get(url, timeout=20).content
        reader = c2pa.Reader(mime, io.BytesIO(data), manifest_data=store_bytes, context=_context())
        try:
            store = json.loads(reader.json())
        finally:
            reader.close()
    except Exception as e:
        return {"checked": True, "found": True, "manifest_id": m["manifestId"], "readable": False,
                "reason": type(e).__name__}
    # 되찾은 기록의 해시는 지금 파일(재압축본)과 맞지 않는 게 정상이다. 서명자와 작업 기록만 쓴다
    return {"checked": True, "found": True, "manifest_id": m["manifestId"], "readable": True,
            "by": "watermark" if "hintValue" in params else "fingerprint", **_store_summary(store)}


OPENAI_URL = "https://api.openai.com/v1/content_provenance_checks"
OPENAI_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def read_openai(data: bytes, mime: str, filename: str | None = None, timeout: float = 20) -> dict[str, Any]:
    """OpenAI 출처 API: OpenAI 생성물의 C2PA·SynthID만 판별한다. 키가 있을 때만 사진을 OpenAI로 보낸다."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key or os.environ.get("ANCHORSHOT_OPENAI_PROVENANCE", "1") == "0":
        return {"checked": False, "reason": "OPENAI_API_KEY 없음"}
    if mime not in OPENAI_TYPES:
        return {"checked": False, "reason": "지원하지 않는 형식"}
    import httpx
    try:
        r = httpx.post(OPENAI_URL, headers={"Authorization": f"Bearer {key}"},
                       files={"file": (filename or "upload", data, mime)}, timeout=timeout)
    except Exception as e:
        return {"checked": False, "reason": type(e).__name__}
    if r.status_code != 200:
        return {"checked": False, "reason": f"HTTP {r.status_code}"}
    out: dict[str, Any] = {"checked": True, "c2pa": None, "synthid": None}
    for x in (r.json().get("results") or []):
        if x.get("type") in ("c2pa", "synthid"):
            out[x["type"]] = {k: x.get(k) for k in ("outcome", "validation_state", "issuer", "model") if k in x}
    return out


def _detected(v: dict | None) -> bool:
    # outcome 값 목록은 OpenAI 문서로 다시 확인해야 한다. 'not'이 들어간 값은 미검출로 본다.
    o = str((v or {}).get("outcome", "")).lower()
    return bool(o) and "not" not in o and ("detect" in o or o in ("present", "found", "verified"))


DEEP_ONLY = {"checked": False, "reason": "깊은 확인에서 확인"}


def analyze(data: bytes, img: Image.Image, facts: dict[str, Any], openai: dict | None = None,
            external: bool = True) -> dict[str, Any]:
    """openai: 호출한 쪽이 이미 OpenAI 출처 API를 불렀다면 그 결과를 넘겨 이중 호출을 막는다.
    external=False(가벼운 확인)면 사진을 외부로 보내는 조회(OpenAI·Adobe)를 하지 않는다."""
    out: dict[str, Any] = {
        "c2pa": read_c2pa(data, facts["mime"]),
        "xmp_source_type": (facts.get("xmp") or {}).get("digital_source_type"),
        "png_ai_keys": sorted(k for k in (facts.get("png_text") or {}) if k in PNG_AI_KEYS),
        "open_watermark": read_open_watermark(img),
        "trustmark": read_trustmark(img),
        # OpenAI 출처 확인은 무료·동기 응답의 결정 근거라 가벼운 확인에서도 부른다(짧은 시간 제한)
        "openai": openai if openai is not None else read_openai(data, facts["mime"], facts.get("filename"),
                                                                 timeout=20 if external else 5),
    }
    # C2PA가 이미 붙어 있으면 되찾을 필요가 없다
    out["recovered"] = ({"checked": False, "reason": "C2PA가 붙어 있음"} if out["c2pa"].get("present")
                        else recover_manifest(data, facts["mime"], out["trustmark"]) if external
                        else dict(DEEP_ONLY))
    ai_marks = []
    rc = out["recovered"]
    if rc.get("readable") and (rc.get("ai_generated") or rc.get("ai_inference")):
        ai_marks.append(f"지워진 C2PA 기록을 되찾음({'워터마크' if rc.get('by') == 'watermark' else '지문'}): "
                        f"AI 생성·AI 사용 기록, 서명자 {rc.get('signer')}")
    c = out["c2pa"]
    if c.get("present") and c.get("ai_generated"):
        ai_marks.append(f"C2PA 소스 유형이 AI 생성({', '.join(t for t in c['source_types'] if t in AI_SOURCE_TYPES)})")
    if c.get("present") and c.get("ai_inference"):
        ai_marks.append("C2PA 작업 기록에 생성형 AI 사용 표시(com.adobe.inference)")
    if out["xmp_source_type"] in AI_SOURCE_TYPES:
        ai_marks.append(f"XMP·IPTC 소스 유형이 AI 생성({out['xmp_source_type']})")
    if out["png_ai_keys"]:
        ai_marks.append(f"PNG 안에 생성 도구 기록({', '.join(out['png_ai_keys'])})")
    if out["open_watermark"].get("found"):
        ai_marks.append(f"공개 워터마크 판독: {out['open_watermark']['found']}")
    oa = out["openai"]
    if oa.get("checked"):
        if _detected(oa.get("synthid")):
            ai_marks.append("OpenAI 출처 API: SynthID 워터마크 검출")
        if _detected(oa.get("c2pa")):
            ai_marks.append("OpenAI 출처 API: OpenAI C2PA 기록 검출")
    out["ai_marks"] = ai_marks
    return out
