"""실행 중인 로컬 서버에 시연 제보를 넣는다: 사건 링크 1개, 보관소의 '예전 보도 사진' 1장, 제보 6건.

사용: python scripts/demo_load.py http://127.0.0.1:3014 갤럭시원본A.jpg 갤럭시원본B.jpg AI이미지.jpg 메타제거AI.png
B는 보관소에 '예전 보도 사진'으로 먼저 넣고, B의 카톡형 사본과 B 조각을 A에 붙인 합성을 제보한다.
"""
from __future__ import annotations

import io
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from anchorshot3.archive import Archive  # noqa: E402

KST = timezone(timedelta(hours=9))


def jpeg(img: Image.Image, q: int, side: int) -> bytes:
    img = img.copy()
    img.thumbnail((side, side))
    b = io.BytesIO()
    img.save(b, "JPEG", quality=q)
    return b.getvalue()


def main() -> int:
    base, a_path, b_path, ai_path, ai_stripped = sys.argv[1:6]
    root = Path(__file__).resolve().parents[1]
    a_img = ImageOps.exif_transpose(Image.open(a_path)).convert("RGB")
    b_img = ImageOps.exif_transpose(Image.open(b_path)).convert("RGB")

    arc = Archive(root / "data" / "v3_archive")
    arc.add(Path(b_path).read_bytes(), kind="external", first_seen="2025-06-01T09:00:00+09:00",
            source="예전 보도 사진(시연용 가정)", store_file=False)
    arc.close()

    c = httpx.Client(base_url=base, timeout=120)
    assert c.post("/api/desk/login", json={"passcode": "21jo"}).status_code == 200
    start = (datetime.now(KST) - timedelta(hours=1)).isoformat(timespec="seconds")
    r = c.post("/api/desk/links", json={"title": "시연 사건: 도심 화재", "slug": "demo-fire", "lat": 37.5665,
                                         "lng": 126.978, "radius_km": 5, "started_at": start})
    print("link", r.status_code)

    w, h = b_img.size
    piece = b_img.crop((w // 4, h // 4, w // 4 + w // 3, h // 4 + h // 3))
    host = a_img.copy()
    pw = host.width // 3
    host.paste(piece.resize((pw, int(piece.height * pw / piece.width))), (host.width // 2, host.height // 3))
    tips = [
        ("galaxy_original.jpg", Path(a_path).read_bytes(), "현장에서 직접 찍었습니다", "a@example.com"),
        ("KakaoTalk_copy.jpg", jpeg(a_img, 85, 1600), "단톡방에서 받은 사진입니다", "b@example.com"),
        ("firefly.jpg", Path(ai_path).read_bytes(), "SNS에서 본 사진", None),
        ("ai_no_meta.png", Path(ai_stripped).read_bytes(), "메신저로 받은 사진", None),
        ("old_photo_again.jpg", jpeg(b_img, 80, 1280), "방금 찍었어요", "c@example.com"),
        ("composite.jpg", jpeg(host, 90, 2400), "불길이 번지는 장면", "d@example.com"),
    ]
    for name, data, desc, contact in tips:
        mime = "image/png" if name.endswith(".png") else "image/jpeg"
        r = c.post("/api/tips", data={"slug": "demo-fire", "description": desc, **({"contact": contact} if contact else {})},
                   files={"file": (name, data, mime)})
        j = r.json()
        t = c.get(f"/api/desk/tips/{j['code']}").json() if r.status_code == 200 else {}
        v3 = t.get("v3") or {}
        print(name, r.status_code, j.get("code"), t.get("verdict"), v3.get("verdict"), v3.get("score"),
              [d["label"] for d in v3.get("decisive", [])])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
