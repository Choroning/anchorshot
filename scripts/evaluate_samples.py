"""실제 사진 폴더에 파이프라인을 돌려 판정표를 낸다. 매 실행마다 빈 임시 보관소를 쓴다.

사용: python scripts/evaluate_samples.py 폴더_또는_파일 ... [--kakao] [--out 결과.md]
--kakao: 각 사진을 카톡 일반 전송처럼(긴 변 1600px, 품질 85, EXIF 제거) 바꾼 사본도 함께 판정한다.
"""
from __future__ import annotations

import argparse
import io
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageOps  # noqa: E402

from anchorshot3 import pipeline  # noqa: E402

EXTS = {".jpg", ".jpeg", ".png", ".heic", ".webp"}


def kakao_like(data: bytes) -> bytes:
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    img.thumbnail((1600, 1600))
    b = io.BytesIO()
    img.save(b, "JPEG", quality=85)
    return b.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--kakao", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    files = []
    for p in map(Path, a.paths):
        files += sorted(x for x in p.rglob("*") if x.suffix.lower() in EXTS) if p.is_dir() else [p]
    rows = ["| 파일 | 손실 | 판정 | 점수 | 결정 근거·주요 가감 |", "|---|---|---|---|---|"]
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as td:
        for f in files:
            variants = [(f"{f.parent.name}/{f.name}", f.read_bytes(), "upload")]
            if a.kakao:
                variants.append((variants[0][0] + " (카톡형 사본)", kakao_like(variants[0][1]), "kakao"))
            for name, data, via in variants:
                try:
                    r = pipeline.analyze(data, filename=f.name, received_at=now, received_via=via,
                                         archive_root=td, add_to_archive=False, use_reverse=False)
                except Exception as e:
                    rows.append(f"| {name} | - | 오류 | - | {type(e).__name__}: {e} |")
                    continue
                d = r["decision"]
                why = [x["label"] for x in d["decisive"]] or \
                      [f"{x['label']} {x['points']:+g}" for x in d["lines"] if x["code"] not in ("base",) and x["points"]]
                rows.append(f"| {name} | {r['loss']['level']} | {d['verdict']} | {d['score']:g} | {'; '.join(why)} |")
    text = "\n".join(rows) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
