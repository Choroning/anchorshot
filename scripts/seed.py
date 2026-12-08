"""Seed the demo newsroom with a replay of the April 2026 Daejeon wolf case.

All tips are synthetic (built from CC-licensed photos in seed_assets/raw with
crafted metadata); the newsroom 한빛일보 is fictional. Ledger entries are real
and are anchored to OpenTimestamps unless ANCHORSHOT_OTS=0.

Usage:  python -m scripts.seed            (resets data/anchorshot.db and data/files)
"""
from __future__ import annotations

import io
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import piexif
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import c2pa_svc, config, db, ledger, registry, service  # noqa: E402
from app.pki import ensure_pki  # noqa: E402
import c2pa  # noqa: E402

RAW = ROOT / "seed_assets" / "raw"
KST = config.KST
TODAY = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
EVENT = {"lat": 36.2896, "lng": 127.3974}  # 대전 오월드
UA_ANDROID = "Mozilla/5.0 (Linux; Android 15; SM-S921N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Mobile Safari/537.36"


def at(hm: str, sec: int = 0) -> datetime:
    h, m = map(int, hm.split(":"))
    return TODAY + timedelta(hours=h, minutes=m, seconds=sec)


def load(name: str, crop: tuple[float, float, float, float] | None = None, mirror=False, size=(4000, 3000)) -> Image.Image:
    im = Image.open(RAW / f"{name}.jpg").convert("RGB")
    if crop:
        w, h = im.size
        im = im.crop((int(crop[0] * w), int(crop[1] * h), int(crop[2] * w), int(crop[3] * h)))
    if mirror:
        im = ImageOps.mirror(im)
    # camera-like resolution (4:3 sensor output)
    return ImageOps.fit(im, size, Image.LANCZOS)


def dms(v: float):
    v = abs(v)
    d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60 * 10000)
    return ((d, 1), (m, 1), (s, 10000))


def exif(make=None, model=None, software=None, taken: datetime | None = None, modified: datetime | None = None,
         gps: tuple[float, float] | None = None, description: str | None = None) -> bytes:
    z, ex, g = {}, {}, {}
    if make: z[piexif.ImageIFD.Make] = make.encode()
    if model: z[piexif.ImageIFD.Model] = model.encode()
    if software: z[piexif.ImageIFD.Software] = software.encode()
    if description: z[piexif.ImageIFD.ImageDescription] = description.encode()
    if taken:
        ex[piexif.ExifIFD.DateTimeOriginal] = taken.strftime("%Y:%m:%d %H:%M:%S").encode()
        ex[piexif.ExifIFD.OffsetTimeOriginal] = b"+09:00"
        z[piexif.ImageIFD.DateTime] = (modified or taken).strftime("%Y:%m:%d %H:%M:%S").encode()
    if gps:
        g = {piexif.GPSIFD.GPSLatitudeRef: b"N", piexif.GPSIFD.GPSLatitude: dms(gps[0]),
             piexif.GPSIFD.GPSLongitudeRef: b"E", piexif.GPSIFD.GPSLongitude: dms(gps[1])}
    return piexif.dump({"0th": z, "Exif": ex, "GPS": g})


def jpeg(im: Image.Image, quality=94, exif_bytes: bytes | None = None) -> bytes:
    b = io.BytesIO()
    kw = {"quality": quality, "subsampling": 0 if quality >= 90 else 2}
    if exif_bytes:
        kw["exif"] = exif_bytes
    im.save(b, "JPEG", **kw)
    return b.getvalue()


def kakao(im: Image.Image, long_edge=1280, quality=78) -> bytes:
    im = im.copy()
    im.thumbnail((long_edge, long_edge), Image.LANCZOS)
    return jpeg(im, quality=quality)


def ai_style(im: Image.Image) -> Image.Image:
    """The 'viral fake': over-smoothed, oversaturated rendering of a wolf on a road."""
    im = im.filter(ImageFilter.SMOOTH_MORE).filter(ImageFilter.SMOOTH_MORE)
    im = ImageEnhance.Color(im).enhance(1.35)
    im = ImageEnhance.Contrast(im).enhance(1.12)
    w, h = im.size
    vign = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(vign)
    d.ellipse((-w * 0.15, -h * 0.2, w * 1.15, h * 1.2), fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(w // 8))
    dark = ImageEnhance.Brightness(im).enhance(0.55)
    return Image.composite(im, dark, vign)


def sd_composite() -> bytes:
    """An open-weights 'generated' composite: wolf pasted under the Daejeon street sign,
    saved at an SDXL native size with the SDXL reference watermark (as the pipeline does)."""
    from app.engine.watermark import embed_sdxl
    bg = ImageOps.fit(Image.open(RAW / "street_kr.jpg").convert("RGB"), (1344, 768), Image.LANCZOS)
    wolf = Image.open(RAW / "wolf_zoo.jpg").convert("RGB")
    w, h = wolf.size
    wolf = wolf.crop((int(w * 0.18), int(h * 0.12), int(w * 0.78), int(h * 0.98))).resize((520, 470), Image.LANCZOS)
    mask = Image.new("L", wolf.size, 0)
    ImageDraw.Draw(mask).ellipse((30, 20, 490, 460), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(28))
    bg.paste(wolf, (700, 300), mask)
    out = embed_sdxl(ai_style(bg))
    b = io.BytesIO(); out.save(b, "PNG"); return b.getvalue()


def screenshot(im: Image.Image) -> bytes:
    canvas = Image.new("RGB", (1080, 2340), (18, 18, 18))
    ph = ImageOps.fit(im, (1080, 1350))
    canvas.paste(ph, (0, 520))
    d = ImageDraw.Draw(canvas)
    d.rectangle((0, 0, 1080, 120), fill=(0, 0, 0))
    d.rectangle((0, 1900, 1080, 2340), fill=(28, 28, 28))
    for i in range(3):
        d.rounded_rectangle((60, 1960 + i * 110, 1020 - i * 180, 2010 + i * 110), 16, fill=(60, 60, 60))
    b = io.BytesIO(); canvas.save(b, "PNG"); return b.getvalue()


def near(dlat: float, dlng: float) -> tuple[float, float]:
    return EVENT["lat"] + dlat, EVENT["lng"] + dlng


def reset() -> None:
    db.reset_for_tests()
    for p in config.DATA_DIR.glob("anchorshot.db*"):
        p.unlink()
    if config.FILES_DIR.exists():
        shutil.rmtree(config.FILES_DIR)
    config.FILES_DIR.mkdir(parents=True, exist_ok=True)


def main() -> None:
    reset()
    ensure_pki()
    db.conn()
    now = datetime.now(KST)
    db.ex("INSERT INTO links(slug, title, description, lat, lng, radius_km, place_label, started_at, created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?)",
          ("wolf-0410", "대전 오월드 늑대 탈출 목격 제보", "늑대를 보셨다면 안전한 거리에서 찍어 보내 주세요. 가까이 다가가지 마세요.",
           EVENT["lat"], EVENT["lng"], 5, "대전 중구 사정동 오월드", at("09:30").isoformat(), at("09:35").isoformat()))
    db.ex("INSERT INTO links(slug, title, description, lat, lng, radius_km, place_label, started_at, created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?)",
          ("jebo", "한빛일보 사진 제보", "사건·사고 현장 사진을 원본으로 보내 주세요.", None, None, 5, "", None,
           (TODAY - timedelta(days=30)).isoformat()))
    wolf = dict(db.q1("SELECT * FROM links WHERE slug='wolf-0410'"))
    general = dict(db.q1("SELECT * FROM links WHERE slug='jebo'"))

    # The viral AI fake: an "AI-generated wolf on a road" carrying an AI C2PA label
    fake_img = ai_style(load("wolf_road", crop=(0.18, 0.05, 0.98, 0.95), size=(1536, 1024)))
    fake_png = io.BytesIO(); fake_img.save(fake_png, "PNG")
    fake_signed = c2pa_svc.sign(
        fake_png.getvalue(), "image/png", signer="aigen", title="wolf_on_road.png", assertions=[], intent="create",
        source_type=c2pa.C2paDigitalSourceType.TRAINED_ALGORITHMIC_MEDIA, generator="Demo AI Image Generator")
    from app.engine.extract import extract_facts
    kf = registry.register_fake(extract_facts(fake_signed)["phash"],
                                "'차도를 걷는 늑대' AI 생성 사진(04.08 확산본)", "가짜 목록 · 데스크 등록")
    db.ex("UPDATE known_fakes SET reports=3 WHERE code=?", (kf,))

    tips = []

    def add(name, data, filename, received, link=wolf, **kw):
        t = service.process_intake(data, filename, link=link, received_at=received, seed=True, **kw)
        tips.append(t)
        print(f"{t['code']} {name:<18} {t['verdict']:<8} {t['score']}/9")
        return t

    # a. 표지판 사진, 편집 앱으로 재저장
    add("street-edited", jpeg(load("street_kr"), 92, exif("samsung", "SM-S911N", "Adobe Photoshop Express 15.4",
        at("09:38"), at("09:49"), near(0.021, -0.012))), "20261101_093812.jpg", at("09:41"),
        description="대덕대로 쪽에서 봤다는 얘기를 듣고 가 봤는데 이미 없었어요. 근처 표지판만 찍어서 밝기만 조금 올렸습니다.")
    # b. 바이럴 AI 가짜 원본 (C2PA AI 표식)
    add("ai-fake", fake_signed, "wolf_on_road.png", at("09:58"),
        description="차도를 걸어다니는 늑대 사진이에요! 단톡방에서 돌고 있어요.")
    # c. 카톡으로 전달받은 사진 (메타데이터 제거·리사이즈)
    add("kakao-forward", kakao(load("wolf_grass")), "KakaoTalk_20261101_100212345.jpg", at("10:06"),
        description="친구가 보내준 사진인데 검은 늑대 같아요. 보문산 근처래요.")
    # d. 서울에서 찍은 사진 (GPS 불일치)
    add("far-location", jpeg(load("seoul_street"), 93, exif("samsung", "SM-S928N", "S928NKSU3AYE1", at("10:14"),
        gps=(37.5590, 126.9080))), "20261101_101402.jpg", at("10:19"),
        description="늑대가 아파트 단지 쪽으로 갔다고 해서 찍었어요. 지금 이 근처예요.")
    # e. 바이럴 가짜의 카톡 전달본 (AI 표식은 지워졌지만 레지스트리와 일치)
    add("fake-forward", kakao(fake_img, 1280, 76), "KakaoTalk_20261101_102511877.jpg", at("10:27"),
        description="늑구 사진 맞나요? 지금 네거리에 있대요. 빨리 보도해 주세요.")
    # e2. 오픈소스 모델(Stable Diffusion) 합성 — 생성사 검증 도구가 없는 유형, 오픈 워터마크로 판독
    add("sd-composite", sd_composite(), "00042-3115592837.png", at("10:33"),
        description="대덕대로 표지판 밑으로 늑대가 지나갔대요. 동네 커뮤니티에 올라온 사진이에요.")
    # f. 제보 링크 라이브 촬영 (원본 확인)
    live = add("live-capture", jpeg(load("wolf_snow", crop=(0.0, 0.08, 0.92, 1.0), size=(1920, 1440)), 92),
               "live_1793500000000.jpg", at("10:41", 7), method="live",
               live_captured_at=at("10:41", 4), user_agent=UA_ANDROID,
               device_location={"lat": near(0.0021, 0.0031)[0], "lng": near(0.0021, 0.0031)[1], "accuracy": 9},
               description="보문산 등산로 입구 숲 쪽으로 천천히 이동 중이에요. 50m쯤 떨어져서 찍었습니다.")
    # g. C2PA 서명 기기로 촬영 (원본 확인)
    cam = jpeg(load("wolf_zoo"), 95, exif("Demo", "C2PA Phone X", "1.0.4", at("10:49"), gps=near(-0.0035, 0.0042)))
    cam_signed = c2pa_svc.sign(cam, "image/jpeg", signer="camera", title="IMG_20261101_104912.jpg",
                               assertions=[], intent="create", generator="Demo Phone Camera")
    cand = add("c2pa-device", cam_signed, "IMG_20261101_104912.jpg", at("10:52"),
               description="오월드 후문 울타리 바깥쪽에서 봤어요. 아직 그 자리에 있습니다.")
    # h. 2년 전 사진 재활용
    add("old-photo", jpeg(load("wolf_zoo", crop=(0.05, 0.0, 0.75, 0.9), mirror=True), 93,
        exif("samsung", "SM-G991N", "G991NKSU4CWC2", datetime(2024, 5, 3, 15, 22, tzinfo=KST))),
        "20240503_152201.jpg", at("11:08"), description="늑대 사진 제보합니다. 방금 찍었어요.")
    # i. C2PA 서명 후 변경된 파일
    t_img = jpeg(load("wolf_snow", crop=(0.3, 0.0, 1.0, 0.85), mirror=True), 94,
                 exif("Demo", "C2PA Phone X", "1.0.4", at("11:12"), gps=near(0.004, -0.002), description="ORIGINAL-FRAME"))
    t_signed = bytearray(c2pa_svc.sign(t_img, "image/jpeg", signer="camera", title="IMG_20261101_111203.jpg",
                                       assertions=[], intent="create", generator="Demo Phone Camera"))
    i = t_signed.find(b"ORIGINAL-FRAME")
    t_signed[i:i + 14] = b"RETOUCHED-COPY"
    add("tampered-c2pa", bytes(t_signed), "IMG_20261101_111203.jpg", at("11:20"),
        description="C2PA 마크가 있는 사진이에요. 확인 부탁드려요.")
    # j. SNS 화면 캡처
    add("screenshot", screenshot(load("wolf_grass", crop=(0.1, 0.0, 0.9, 1.0), mirror=True)), "Screenshot_20261101-113102_Instagram.png",
        at("11:34"), description="인스타에서 본 사진 캡처했어요. 대전 늑대라고 올라왔어요.")
    # l. 일반 제보: 아이폰 업로드 (GPS 없음)
    add("iphone-general", jpeg(load("car_crash", crop=(0.0, 0.25, 0.85, 1.0)), 92,
        exif("Apple", "iPhone 15 Pro", "18.6.2", at("12:03"))), "IMG_4821.jpeg", at("12:10"), link=general,
        description="강변북로 진입로에서 추돌 사고가 났어요. 다친 사람은 없어 보입니다.")

    # Desk decisions already made earlier today
    by = {t["code"]: t for t in tips}
    for t in tips:
        if t["verdict"] == "danger" and t["description"].startswith("차도를"):
            service.desk_action(t["code"], "flag", "'차도를 걷는 늑대' AI 생성 사진(04.08 확산본)")
    service.desk_action(cand["code"], "publish")
    service.desk_action(cand["code"], "candidate")
    db.ex("UPDATE audit SET at=? WHERE actor='데스크'", (at("12:20").isoformat(),))
    db.ex("UPDATE tips SET decided_at=? WHERE decided_at IS NOT NULL", (at("12:20").isoformat(),))

    # Anchor every seeded ledger entry for real (skipped when ANCHORSHOT_OTS=0)
    if config.OTS_ENABLED:
        for r in db.q("SELECT seq, entry_hash, tip_id FROM ledger ORDER BY seq"):
            ledger._submit(r["seq"], r["entry_hash"])
            service.refresh_ledger_check(r["tip_id"])
    # landing hero image = the verified live capture
    shutil.copy(config.FILES_DIR / live["code"] / "preview.jpg", ROOT / "web" / "static" / "img" / "hero.jpg")
    print("stats:", service.stats(), "ledger:", ledger.verify_chain())


if __name__ == "__main__":
    main()
