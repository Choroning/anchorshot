"""실제 사진으로 보관소 시나리오 세 가지를 돌린다: 재유포, 합성 원재료, 가짜 목록.

사용: python scripts/scenario_real.py 사진A.jpg 사진B.jpg 가짜사진.png
"""
from __future__ import annotations

import io
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageOps  # noqa: E402

from anchorshot3 import pipeline  # noqa: E402
from anchorshot3.archive import Archive  # noqa: E402


def load(p: str) -> Image.Image:
    return ImageOps.exif_transpose(Image.open(p)).convert("RGB")


def to_jpeg(img: Image.Image, q: int = 85, side: int = 1600) -> bytes:
    img = img.copy()
    img.thumbnail((side, side))
    b = io.BytesIO()
    img.save(b, "JPEG", quality=q)
    return b.getvalue()


def show(title: str, r: dict) -> None:
    d = r["decision"]
    why = "; ".join(f"{x['label']}: {x['detail']}" for x in d["decisive"]) or "결정 근거 없음"
    print(f"- {title}: **{d['verdict']} {d['score']:g}점** — {why}")


def main() -> int:
    a_path, b_path, fake_path = sys.argv[1:4]
    event = datetime(2026, 12, 7, 8, 30, tzinfo=timezone.utc)
    now = event + timedelta(hours=2)
    a_img, b_img = load(a_path), load(b_path)
    with tempfile.TemporaryDirectory() as td:
        arc = Archive(td)
        arc.add(Path(a_path).read_bytes(), kind="external", first_seen=(event - timedelta(days=400)).isoformat(),
                source="예전 보도 사진(가정)")
        arc.add(Path(fake_path).read_bytes(), kind="fake", first_seen=event.isoformat(), label="팩트체크 기관 등록 가짜",
                source="가짜 목록")
        arc.close()

        r = pipeline.analyze(to_jpeg(a_img, 80, 1280), filename="reupload.jpg", received_at=now, received_via="kakao",
                             event_time=event, archive_root=td, add_to_archive=False, use_reverse=False)
        show("예전 사진을 카톡 화질로 다시 제보", r)

        w, h = a_img.size
        piece = a_img.crop((w // 4, h // 4, w // 4 + w // 3, h // 4 + h // 3))
        host = b_img.copy()
        host.paste(piece.resize((host.width // 3, int(piece.height * (host.width // 3) / piece.width))),
                   (host.width // 2, host.height // 3))
        r = pipeline.analyze(to_jpeg(host, 90, 2400), filename="composite.jpg", received_at=now, received_via="upload",
                             event_time=event, archive_root=td, add_to_archive=False, use_reverse=False)
        show("다른 사진(B)에 예전 사진(A) 일부를 붙인 합성", r)

        r = pipeline.analyze(to_jpeg(load(fake_path), 75, 1400), filename="fake_copy.jpg", received_at=now,
                             received_via="kakao", event_time=event, archive_root=td, add_to_archive=False,
                             use_reverse=False)
        show("가짜 목록에 오른 사진을 재압축해 다시 제보", r)

        r = pipeline.analyze(to_jpeg(b_img, 85, 1600), filename="unrelated.jpg", received_at=now, received_via="kakao",
                             event_time=event, archive_root=td, add_to_archive=False, use_reverse=False)
        show("보관소와 무관한 사진(B)의 카톡형 사본", r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
