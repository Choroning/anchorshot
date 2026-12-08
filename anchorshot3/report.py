"""판정 결과를 데스크가 읽는 한 장 보고서(Markdown)로 만든다."""
from __future__ import annotations

from typing import Any


def _pts(p: float) -> str:
    return f"{p:+g}" if p else "0"


def to_markdown(r: dict[str, Any]) -> str:
    d, f, c, loss = r["decision"], r["file"], r["context"], r["loss"]
    out = [f"# 판정: {d['verdict']} · {d['score']:g}점", ""]
    out.append(f"- 파일: {f['filename'] or '(이름 없음)'} · {f['format']} {f['width']}×{f['height']} · SHA-256 {f['sha256'][:16]}…")
    out.append(f"- 받은 경로: {c['received_via']} · 받은 시각 {c['received_at']}"
               + (f" · 사건 시각 {c['event_time']}" if c["event_time"] else ""))
    if c.get("source_url"):
        out.append(f"- 가져온 곳: {c['source_url']}")
    out.append("")
    if d["decisive"]:
        out.append("## 결정 근거")
        out.append("")
        out += [f"- **{x['label']}**: {x['detail']}" for x in d["decisive"]]
        out.append("")
    out.append("## 점수 근거")
    out.append("")
    out.append("| 근거 | 점수 | 내용 |")
    out.append("|---|---|---|")
    for x in d["lines"]:
        out.append(f"| {x['label']} | {_pts(float(x['points']))} | {x.get('detail', '')} |")
    out.append(f"| 합계 | {d['raw_score']:g} | 0–100으로 자른 뒤 판정 규칙 적용 → {d['score']:g} |")
    out.append("")
    out.append("## 다음 행동")
    out.append("")
    out += [f"- {a}" for a in d["next_actions"]]
    out.append("")
    nc = dict(r["provenance"].get("not_checked_reasons") or {})
    if not r["detectors"]["sightengine"].get("checked"):
        nc["sightengine"] = r["detectors"]["sightengine"].get("reason")
    if not r["reverse_search"].get("checked"):
        nc["reverse_search"] = r["reverse_search"].get("reason")
    if nc:
        out.append("## 이번에 돌리지 않은 검사")
        out.append("")
        names = {"open_watermark": "공개 워터마크", "trustmark": "TrustMark", "openai": "OpenAI 출처 API",
                 "recovered": "지워진 C2PA 되찾기", "sightengine": "AI 생성·얼굴 합성 탐지(Sightengine)",
                 "reverse_search": "역이미지 검색"}
        out += [f"- {names.get(k, k)}: {v}" for k, v in nc.items()]
        out.append("")
    out.append(f"손실 등급 {loss['level']}({loss['label']}): 포렌식 결과에 {loss['r']}배만 반영했다.")
    return "\n".join(out) + "\n"
