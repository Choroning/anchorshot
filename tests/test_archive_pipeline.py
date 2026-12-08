"""보관소(재유포·합성 원재료·가짜 목록)와 파이프라인 전체: 기대값은 docs/DESIGN.md 2-3, 2-7, 3-3."""
import io
from datetime import timedelta

from PIL import Image

from anchorshot3 import ledger, pipeline
from anchorshot3.archive import Archive
from conftest import camera_photo, jpeg, png, recompressed, scene


def run(data, tmp_path, received, event_time=None, **kw):
    return pipeline.analyze(data, received_at=received, event_time=event_time, archive_root=tmp_path,
                            use_reverse=False, **kw)


def codes(r):
    return {x["code"] for x in r["decision"]["decisive"]} | {x["code"] for x in r["decision"]["lines"]}


def test_fresh_camera_photo(tmp_path, received, event_time):
    r = run(camera_photo(seed=11), tmp_path, received, event_time, event_id="E1", reporter="A")
    assert r["loss"]["level"] == "L0"
    assert r["decision"]["score"] == 60                          # 50 + 0 + 10(카메라 원본 특징)
    assert r["decision"]["verdict"] == "확인 필요"


def test_messenger_copy_example(tmp_path, received, event_time):
    r = run(recompressed(camera_photo(seed=12), 85, 1600), tmp_path, received, event_time, received_via="kakao")
    assert r["loss"]["level"] == "L2"
    assert r["decision"]["score"] == 40 and r["decision"]["verdict"] == "확인 필요"
    assert r["decision"]["next_actions"][0].startswith("원본 파일을 먼저 요청")


def test_ai_mark_png(tmp_path, received):
    r = run(png(scene(13, 1024, 1024), {"parameters": "a wolf on a road, Steps: 30"}), tmp_path, received)
    assert r["decision"]["verdict"] == "위험"
    assert "ai_mark" in codes(r)


def test_metadata_transplant_example(tmp_path, received):
    from conftest import camera_exif
    img = scene(14)
    data = jpeg(img, 75, camera_exif(thumb_from=img))
    r = run(data, tmp_path, received)
    assert r["loss"]["level"] == "L1"
    assert r["decision"]["score"] == 30                          # 50 - 5 - 15
    assert r["decision"]["verdict"] == "위험 의심"


def test_reupload_before_event(tmp_path, received, event_time):
    a = Archive(tmp_path)
    old = camera_photo(seed=15)
    a.add(old, kind="external", first_seen=(event_time - timedelta(days=700)).isoformat(), source="news.example/2024")
    a.close()
    r = run(recompressed(old, 80, 1280), tmp_path, received, event_time)
    assert r["decision"]["verdict"] == "위험"
    assert "before_event" in codes(r)


def test_shared_fake_list(tmp_path, received, event_time):
    a = Archive(tmp_path)
    fake = jpeg(scene(16), 90)
    a.add(fake, kind="fake", first_seen=event_time.isoformat(), label="AI 합성 홍수 사진", source="팩트체크 기관")
    a.close()
    r = run(recompressed(fake, 75, 1400), tmp_path, received, event_time)
    assert "fake_list" in codes(r) and r["decision"]["verdict"] == "위험"


def test_donor_partial_match(tmp_path, received, event_time):
    donor = scene(17)
    a = Archive(tmp_path)
    a.add(jpeg(donor, 92), kind="external", first_seen=(event_time - timedelta(days=30)).isoformat(),
          source="zoo.example/wolf")
    a.close()
    host = scene(18)
    host.paste(donor.crop((300, 300, 900, 800)), (1100, 600))   # 다른 사진의 조각을 붙인 합성
    r = run(jpeg(host, 92), tmp_path, received, event_time)
    assert "donor" in codes(r) and r["decision"]["verdict"] == "위험"


def test_same_event_overlap_is_not_donor(tmp_path, received, event_time):
    big = scene(19, 3000, 1500)
    a_view = big.crop((0, 0, 2000, 1500))
    b_view = big.crop((900, 0, 2900, 1500))                     # 같은 장면을 겹치게 다른 범위로
    run(jpeg(a_view, 92), tmp_path, received, event_time, event_id="E9", reporter="A")
    r = run(jpeg(b_view, 92), tmp_path, received, event_time, event_id="E9", reporter="B")
    assert "donor" not in codes(r)                              # 같은 사건 다른 제보는 합성 근거가 아니다
    assert not any(x["code"] == "cross_report" for x in r["decision"]["lines"])  # 교차 제보 가점은 없다


def test_composite_from_same_event_reports_is_donor(tmp_path, received, event_time):
    """같은 사건의 다른 제보 사진(A)을 바탕으로 또 다른 제보(B)의 조각을 붙인 합성은 위험이다(시연 데스크에서 발견한 결함)."""
    a_img, b_img = scene(30), scene(31)
    run(jpeg(a_img, 92), tmp_path, received, event_time, event_id="E5", reporter="X")
    run(jpeg(b_img, 92), tmp_path, received, event_time, event_id="E5", reporter="Y")
    host = a_img.copy()
    host.paste(b_img.crop((300, 300, 900, 800)), (1100, 600))   # test_donor_partial_match와 같은 조각 크기
    r = run(jpeg(host, 90), tmp_path, received, event_time, event_id="E5", reporter="Z")
    assert "donor" in codes(r) and r["decision"]["verdict"] == "위험"


def test_no_false_partial_match_between_simple_graphics(tmp_path):
    """단순 도형 그림끼리 일치점이 우연히 맞아 합성 원재료로 잡히던 오탐의 회귀 시험."""
    import random
    from PIL import ImageDraw

    def blocks(seed):
        rnd = random.Random(seed)
        img = Image.new("RGB", (1600, 1200), (rnd.randrange(255), rnd.randrange(255), rnd.randrange(255)))
        d = ImageDraw.Draw(img)
        for _ in range(40):
            x, y = rnd.randrange(1600), rnd.randrange(1200)
            d.rectangle([x, y, x + rnd.randrange(80, 600), y + rnd.randrange(80, 500)],
                        fill=(rnd.randrange(255), rnd.randrange(255), rnd.randrange(255)))
        return jpeg(img, 90)

    a = Archive(tmp_path)
    for s in range(1, 13):
        a.add(blocks(s), kind="report", first_seen="2026-12-07T00:00:00+09:00", event_id="E", store_file=False)
    assert a.search(blocks(202)) == []
    a.close()


def test_ledger_chain(tmp_path, received):
    run(camera_photo(seed=20), tmp_path, received)
    run(camera_photo(seed=21), tmp_path, received)
    p = tmp_path / "ledger.jsonl"
    assert ledger.verify(p)
    lines = p.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"via": "upload"', '"via": "kakao"')
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert not ledger.verify(p)
