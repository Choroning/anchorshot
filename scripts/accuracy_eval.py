"""17쪽판 시험 세트(정상 17·AI 가짜 4·합성 48)로 옛 포렌식과 v3 판정을 나란히 잰다.

사진은 옛 저장소(03_Assignments/앵커샷)의 research/images, seed_assets/raw, 10주차 device_photos를 그대로 쓰고,
합성 48장은 옛 scripts/forensics_check.py의 composites()와 같은 규칙으로 만든다.
보관소 조건 A: 비어 있음(파일만 분석). 조건 B: 늑대 사진 4장이 예전 제보로 보관소에 있음.
실행: python scripts/accuracy_eval.py [--out docs/accuracy.md]
"""
from __future__ import annotations

import argparse
import glob
import io
import itertools
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OLD = ROOT.parents[1] / "앵커샷"
from anchorshot3 import pipeline  # noqa: E402
from anchorshot3.archive import Archive  # noqa: E402
from app.engine import forensics  # noqa: E402  (옛 앵커샷 포렌식과 같은 코드)

KST = timezone(timedelta(hours=9))
CAUGHT = ("위험", "위험 의심")
WOLVES = ["wolf_road.jpg", "wolf_grass.jpg", "wolf_snow.jpg", "wolf_zoo.jpg"]


def jpg(im: Image.Image, q: int) -> bytes:
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q)
    return b.getvalue()


def real_and_fake() -> tuple[list, list]:
    pats = ["research/images/*.jpg", "seed_assets/raw/*.jpg", "../10주차_온라인_수업_및_과제/test_harness/device_photos/*.jp*g"]
    files = sorted({f for p in pats for f in glob.glob(str(OLD / p))})
    real = [(Path(f).name, Path(f).read_bytes()) for f in files if "fake" not in Path(f).name]
    fake = [(Path(f).name, Path(f).read_bytes()) for f in files if "fake" in Path(f).name]
    return real, fake


def composites() -> list:
    def load(name, side=1280):
        im = Image.open(OLD / "seed_assets" / "raw" / name).convert("RGB")
        im.thumbnail((side, side))
        return im

    out = []
    for bg, fg in itertools.product(["seoul_street.jpg", "street_kr.jpg", "car_crash.jpg"], WOLVES):
        base = Image.open(io.BytesIO(jpg(load(bg), 93))).convert("RGB")
        W, H = base.size
        for fq, scale, feather in [(40, 0.28, 10), (60, 0.28, 10), (40, 0.36, 14), (75, 0.28, 8)]:
            src = Image.open(io.BytesIO(jpg(load(fg, 640), fq))).convert("RGB")
            sw, sh = src.size
            crop = src.crop((int(sw * .2), int(sh * .2), int(sw * .8), int(sh * .85)))
            w = int(W * scale)
            crop = crop.resize((w, int(w * crop.height / crop.width)), Image.LANCZOS)
            mask = Image.new("L", crop.size, 0)
            ImageDraw.Draw(mask).ellipse((feather, feather, crop.width - feather, crop.height - feather), fill=255)
            t = base.copy()
            t.paste(crop, (int(W * .55), int(H * .55)), mask.filter(ImageFilter.GaussianBlur(feather)))
            out.append((f"{bg[:-4]}+{fg[:-4]} q{fq} s{scale}", jpg(t, 93)))
    return out


def old_flag(data: bytes) -> bool:
    im = Image.open(io.BytesIO(data))
    return bool(forensics.analyze(data, ImageOps.exif_transpose(im).convert("RGB"), fmt=im.format).get("signals"))


def v3(data: bytes, name: str, archive: str | None) -> dict:
    return pipeline.analyze(data, filename=name, received_at=datetime(2026, 12, 7, 10, 0, tzinfo=KST),
                            archive_root=archive, add_to_archive=False, use_reverse=False, use_weather=False,
                            write_ledger=False)["decision"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    os.environ.setdefault("ANCHORSHOT_WEATHER", "0")
    real, fake = real_and_fake()
    comp = composites()
    sets = [("정상(AI 가짜 아님)", real, False), ("AI 가짜(실제 사건)", fake, True), ("합성(가장자리 흐림)", comp, True)]

    with tempfile.TemporaryDirectory() as empty, tempfile.TemporaryDirectory() as filled:
        arc = Archive(filled)
        for i, w in enumerate(WOLVES):
            arc.add((OLD / "seed_assets" / "raw" / w).read_bytes(), kind="report", reporter=f"예전 제보자{i}",
                    first_seen="2026-04-08T09:00:00+09:00", source="예전 제보", store_file=False)
        arc.close()

        rows, detail = [], []
        for title, items, is_fake in sets:
            old_hits = sum(old_flag(d) for _, d in items)
            va = [v3(d, n, empty) for n, d in items]
            vb = [v3(d, n, filled) for n, d in items]
            ca, cb = sum(x["verdict"] in CAUGHT for x in va), sum(x["verdict"] in CAUGHT for x in vb)
            what = "잡음" if is_fake else "오탐"
            rows.append(f"| {title} | {len(items)} | {old_hits} | {ca} | {cb} | {what} |")
            dist_a = Counter(x["verdict"] for x in va)
            dist_b = Counter(x["verdict"] for x in vb)
            detail.append(f"- {title}: 조건 A {dict(dist_a)} · 조건 B {dict(dist_b)}")
            if not is_fake:
                for (n, _), x, y in zip(items, va, vb):
                    if x["verdict"] in CAUGHT or y["verdict"] in CAUGHT:
                        why = [d["label"] for d in (y["decisive"] or x["decisive"])] or \
                              [f"{l['label']} {l['points']:+g}" for l in (y if y["verdict"] in CAUGHT else x)["lines"]
                               if l["code"] not in ("base",) and l["points"]]
                        detail.append(f"\t- 오탐 {n}: A {x['verdict']} {x['score']:g} · B {y['verdict']} {y['score']:g} · {'; '.join(why)}")
            else:
                for (n, _), x in list(zip(items, va))[:0 if len(items) > 10 else len(items)]:
                    why = [d["label"] for d in x["decisive"]] or \
                          [f"{l['label']} {l['points']:+g}" for l in x["lines"] if l["code"] != "base" and l["points"]]
                    detail.append(f"\t- {n}: A {x['verdict']} {x['score']:g} · {'; '.join(why)}")

    text = "\n".join([
        "| 세트 | 장수 | 옛 포렌식 표시 | v3 조건 A(보관소 비어 있음) | v3 조건 B(늑대 원본이 보관소에 있음) | 숫자의 뜻 |",
        "|---|---|---|---|---|---|", *rows, "",
        "v3의 '표시'는 판정이 위험 또는 위험 의심인 경우다. API 키가 필요한 기능(Sightengine·역검색·SynthID·soft binding)은 끈 상태다.", "",
        *detail, ""])
    print(text)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
