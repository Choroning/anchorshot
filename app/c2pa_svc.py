"""C2PA (Content Credentials) verification and intake-credential issuance.

Reading: c2pa-rs via c2pa-python, verifying against configured trust anchors.
Issuing: every received original gets an AnchorShot intake credential. If the
original already carries a manifest it becomes the parent ingredient, so the
provenance chain from the camera (or AI generator) is preserved.
"""
from __future__ import annotations

import io
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import c2pa

from .pki import signer_material, trust_anchors_pem

AI_SOURCE_TYPES = {
    "trainedAlgorithmicMedia", "compositeWithTrainedAlgorithmicMedia",
    "algorithmicMedia", "compositeSynthetic", "trainedAlgorithmicData",
}
CAPTURE_SOURCE_TYPES = {"digitalCapture", "computationalCapture", "compositeCapture"}
EDIT_ACTIONS = {
    "c2pa.edited", "c2pa.filtered", "c2pa.cropped", "c2pa.color_adjustments",
    "c2pa.resized", "c2pa.drawing", "c2pa.orientation", "c2pa.placed", "c2pa.removed",
    "c2pa.edited.metadata",
}
ACTION_KO = {
    "c2pa.created": "생성", "c2pa.opened": "열기", "c2pa.edited": "편집", "c2pa.filtered": "필터",
    "c2pa.cropped": "자르기", "c2pa.color_adjustments": "색 보정", "c2pa.resized": "크기 변경",
    "c2pa.drawing": "그리기", "c2pa.orientation": "회전", "c2pa.placed": "합성 배치",
    "c2pa.removed": "지우기", "c2pa.converted": "형식 변환", "c2pa.published": "게시",
    "c2pa.edited.metadata": "메타데이터 편집",
}
# 데스크 직원이 용어 없이 읽도록 한 줄 설명(Content Credentials Verify의 프로세스 패널을 REA로 관찰해 가져온 방식)
ACTION_DESC = {
    "c2pa.created": "새로 만든 파일", "c2pa.opened": "이미 있던 파일을 열었음",
    "c2pa.edited": "내용을 고쳤음", "c2pa.filtered": "필터를 씌웠음",
    "c2pa.cropped": "화면 일부를 잘라냈음", "c2pa.color_adjustments": "밝기·채도·노출을 조정했음",
    "c2pa.resized": "크기를 바꿨음", "c2pa.drawing": "그림·글씨를 덧그렸음",
    "c2pa.orientation": "방향을 돌렸음", "c2pa.placed": "다른 이미지를 합성해 넣었음",
    "c2pa.removed": "일부를 지웠음", "c2pa.converted": "파일 형식을 바꿨음",
    "c2pa.published": "게시했음", "c2pa.edited.metadata": "촬영 정보 등 메타데이터만 고쳤음",
}


TRUST_DIR = Path(__file__).resolve().parent / "trust"
# 공식 목록(2026-11 c2pa-org/conformance-public)과 2026-01 동결된 임시 목록(ITL)을 구분해 보여 준다 — C2PA 검증기 규정
TRUST_FILES = {"official": TRUST_DIR / "C2PA-TRUST-LIST.pem", "interim": TRUST_DIR / "C2PA-INTERIM-TRUST-LIST.pem"}
TIER_KO = {"official": "공식 C2PA 신뢰 목록", "interim": "C2PA 임시 신뢰 목록(2026-01 동결)",
           "demo": "시연용 데모 인증서(실제 제조사 아님)"}


def _anchors(tier: str) -> str:
    if tier == "demo":
        return trust_anchors_pem()
    p = TRUST_FILES[tier]
    return p.read_text(encoding="ascii") if p.exists() else ""


@lru_cache(maxsize=4)
def _context(tier: str = "all") -> c2pa.Context:
    pem = "".join(_anchors(t) for t in ("official", "interim", "demo")) if tier == "all" else _anchors(tier)
    settings = c2pa.Settings.from_json(json.dumps({
        "trust": {"trust_anchors": pem},
        "verify": {"verify_trust": True, "remote_manifest_fetch": False,
                   "ocsp_fetch": os.environ.get("ANCHORSHOT_OCSP", "1") != "0"},
        "core": {"allow_redirects": False, "max_decompressed_manifest_size_in_mb": 8},
    }))
    return c2pa.Context(settings)


def _trust_tier(data: bytes, mime: str) -> str:
    """Which anchor set makes an already-Trusted manifest trusted."""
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
    return "demo"


def _short_type(url: str | None) -> str | None:
    if not url:
        return None
    return url.rstrip("/").rsplit("/", 1)[-1]


def _collect_actions(manifest: dict) -> list[dict]:
    out = []
    for a in manifest.get("assertions", []):
        label = a.get("label", "")
        if label.startswith("c2pa.actions"):
            for act in (a.get("data") or {}).get("actions", []):
                agent = act.get("softwareAgent")
                if isinstance(agent, dict):
                    agent = agent.get("name")
                out.append({
                    "action": act.get("action"),
                    "source_type": _short_type(act.get("digitalSourceType")),
                    "agent": agent,
                })
    return out


def _first_actions_assertion(manifest: dict) -> dict:
    # Verify는 c2pa.actions.v2와 c2pa.actions 중 먼저 나온 하나만 읽는다(REA 분석, nodes/2 스크립트 42행)
    for a in manifest.get("assertions", []):
        if a.get("label") in ("c2pa.actions", "c2pa.actions.v2"):
            return a.get("data") or {}
    return {}


def _is_captured_original(manifest: dict) -> bool:
    """촬영 원본 = 활성 기록의 작업이 c2pa.created 1건뿐이고 촬영 계열 소스일 때(Verify isCapturedMedia와 같은 규칙)."""
    acts = _first_actions_assertion(manifest).get("actions") or []
    if len(acts) != 1 or acts[0].get("action") != "c2pa.created":
        return False
    src = acts[0].get("digitalSourceType") or (acts[0].get("parameters") or {}).get("digitalSourceType") or ""
    return any(t in src for t in CAPTURE_SOURCE_TYPES)


def _has_inference(manifest: dict) -> bool:
    """작업 기록의 생성형 AI 사용 표시(Verify hasInference가 읽는 com.adobe.inference)."""
    return bool((_first_actions_assertion(manifest).get("metadata") or {}).get("com.adobe.inference"))


def _generator(m: dict) -> str:
    gens = m.get("claim_generator_info") or []
    return m.get("claim_generator") or ", ".join(
        f"{g.get('name', '')} {g.get('version', '')}".strip() for g in gens if isinstance(g, dict)
    )


def _history(manifests: dict, label: str | None, seen: set | None = None) -> list[dict]:
    """부모(ingredient) 매니페스트부터 오래된 순으로 단계별 앱·작업을 편다."""
    seen = seen if seen is not None else set()
    if not label or label in seen or label not in manifests:
        return []
    seen.add(label)
    m = manifests[label]
    steps: list[dict] = []
    for ing in m.get("ingredients") or []:
        steps += _history(manifests, ing.get("active_manifest"), seen)
    acts = [
        {"action": a["action"], "label": ACTION_KO.get(a["action"], a["action"]),
         "desc": ACTION_DESC.get(a["action"], "")}
        for a in _collect_actions(m) if a.get("action")
    ]
    steps.append({"app": _generator(m), "actions": acts})
    return steps


def read_manifest(data: bytes, mime: str) -> dict[str, Any]:
    """Summarize the C2PA manifest store of a file. Never raises."""
    try:
        reader = c2pa.Reader(mime, io.BytesIO(data), context=_context())
    except Exception as e:  # ManifestNotFound, unsupported format, malformed JUMBF
        msg = str(e)
        if "ManifestNotFound" in type(e).__name__ or "no JUMBF" in msg or "ManifestNotFound" in msg:
            return {"present": False}
        return {"present": False, "error": msg[:200]}
    try:
        store = json.loads(reader.json())
        state = reader.get_validation_state() or "Unknown"
        results = reader.get_validation_results() or {}
    finally:
        try:
            reader.close()
        except Exception:
            pass
    active_label = store.get("active_manifest")
    manifests = store.get("manifests", {})
    active = manifests.get(active_label, {})
    sig = active.get("signature_info") or {}
    gens = active.get("claim_generator_info") or []
    generator = active.get("claim_generator") or ", ".join(
        f"{g.get('name', '')} {g.get('version', '')}".strip() for g in gens if isinstance(g, dict)
    )
    actions = _collect_actions(active)
    all_source_types = set()
    for m in manifests.values():
        for act in _collect_actions(m):
            if act["source_type"]:
                all_source_types.add(act["source_type"])
    failures = []
    am = results.get("activeManifest") or {}
    for f in am.get("failure", []) or []:
        failures.append(f.get("code"))
    custom = {}
    for a in active.get("assertions", []):
        if a.get("label") == "kr.anchorshot.intake":
            custom = a.get("data") or {}
    return {
        "present": True,
        "state": state,  # Trusted | Valid | Invalid
        "trust_tier": _trust_tier(data, mime) if state == "Trusted" else None,
        "signer": sig.get("common_name") or sig.get("issuer"),
        "issuer": sig.get("issuer"),
        "signed_at": sig.get("time"),
        "generator": generator,
        "actions": actions,
        "history": _history(manifests, active_label),
        "source_types": sorted(all_source_types),
        "ai_generated": bool(all_source_types & AI_SOURCE_TYPES),
        "capture": bool(all_source_types & CAPTURE_SOURCE_TYPES),
        "captured_original": _is_captured_original(active),
        "ai_inference": _has_inference(active),
        "edit_actions": sorted({a["action"] for a in actions if a["action"] in EDIT_ACTIONS}),
        "ingredients": len(active.get("ingredients", []) or []),
        "manifest_count": len(manifests),
        "failures": failures,
        "anchorshot": custom,
    }


def _signer(name: str) -> c2pa.Signer:
    m = signer_material(name)
    info = c2pa.C2paSignerInfo(c2pa.C2paSigningAlg.ES256, m.chain_pem, m.key_pem, None)
    return c2pa.Signer.from_info(info)


def sign(data: bytes, mime: str, *, signer: str, title: str, assertions: list[dict],
         intent: str = "edit", source_type: c2pa.C2paDigitalSourceType | None = None,
         generator: str = "AnchorShot Intake", actions: list[dict] | None = None) -> bytes:
    """Sign `data` and return the new asset bytes (manifest embedded)."""
    manifest: dict[str, Any] = {
        "claim_generator_info": [{"name": generator, "version": "1.0"}],
        "title": title,
        "format": mime,
        "assertions": list(assertions),
    }
    if actions:
        manifest["assertions"].append({"label": "c2pa.actions", "data": {"actions": actions}})
    builder = c2pa.Builder(manifest, context=_context())
    if intent == "create":
        builder.set_intent(c2pa.C2paBuilderIntent.CREATE,
                           source_type or c2pa.C2paDigitalSourceType.DIGITAL_CAPTURE)
    elif intent == "edit":
        builder.set_intent(c2pa.C2paBuilderIntent.EDIT)
    out = io.BytesIO()
    builder.sign(_signer(signer), mime, io.BytesIO(data), out)
    return out.getvalue()


def issue_intake_credential(data: bytes, mime: str, *, tip_code: str, payload: dict) -> bytes | None:
    """AnchorShot intake credential; original manifest (if any) kept as parent."""
    try:
        return sign(
            data, mime, signer="intake", title=f"AnchorShot {tip_code}",
            assertions=[{"label": "kr.anchorshot.intake", "data": payload}],
            intent="edit",
        )
    except Exception:
        return None
