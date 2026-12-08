"""촬영 기기 대조와 현장 정보(태양·날씨)."""
from __future__ import annotations

from datetime import datetime, timedelta

import piexif

from anchorshot3 import device, pipeline, scene
from anchorshot3.facts import extract
from conftest import KST, camera_exif, jpeg, scene as make_scene

SEOUL = (37.5665, 126.9780)


def codes(items):
    return [i["code"] for i in items]


def test_sun_solstice_noon_altitude():
    # 하짓날 서울 남중고도 = 90 - 위도 + 23.44 ≈ 75.9°, 남중 때 해는 정남
    day = datetime(2026, 6, 21, tzinfo=KST)
    best = max(((scene.sun_position(day + timedelta(minutes=m), *SEOUL), m) for m in range(600, 900)),
               key=lambda x: x[0][0])
    (alt, az), minute = best
    assert abs(alt - (90 - SEOUL[0] + 23.44)) < 0.3
    assert 170 < az < 190
    assert 12 * 60 + 20 <= minute <= 12 * 60 + 45   # 경도 127°라 남중은 12시 30분 전후


def test_sun_text_night_and_shadow():
    assert "밤" in scene.sun_info(datetime(2026, 12, 7, 23, 0, tzinfo=KST), *SEOUL)["text"]
    s = scene.sun_info(datetime(2026, 12, 7, 15, 0, tzinfo=KST), *SEOUL)
    assert s["from"] in ("남서", "서") and s["shadow_to"] in ("북동", "동") and s["shadow_ratio"] > 1


def test_weather_parsing():
    j = {"latitude": 37.55, "longitude": 127.0, "hourly": {
        "time": [f"2026-12-07T{h:02d}:00" for h in range(24)],
        "temperature_2m": [1.0] * 24, "cloud_cover": [100] * 24, "weather_code": [61] * 24,
        "precipitation": [0.5] * 24}}
    w = scene.weather_from_response(j, datetime(2026, 12, 7, 9, 40, tzinfo=KST))
    assert w["checked"] and w["sky"] == "약한 비" and w["time"] == "2026-12-07T09:00" and w["precipitation_3h"] == 1.5


def test_device_uploader_mismatch():
    f = {"make": "samsung", "model": "SM-S911N"}
    items, info = device.check(f, "iPhone · Safari")
    assert codes(items) == ["device_uploader"] and info["uploader_match"] is False
    items, info = device.check(f, "Android · Chrome")
    assert items == [] and info["uploader_match"] is True
    items, _ = device.check(f, "Windows · Chrome")   # PC 업로드는 대조하지 않는다
    assert items == []


def test_device_parent_compare():
    f = {"make": "samsung", "model": "SM-S911N"}
    assert codes(device.check(f, parent={"make": "Apple", "model": "iPhone 15"})[0]) == ["device_parent"]
    assert codes(device.check(f, parent={"make": "samsung", "model": "SM-S911N"})[0]) == ["device_parent_same"]
    assert codes(device.check(f, parent={"make": None, "model": None})[0]) == ["device_parent_new"]


def _gps_exif(lat, lng):
    ex = piexif.load(camera_exif())

    def dms(v):
        d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60 * 100)
        return ((d, 1), (m, 1), (s, 100))
    ex["GPS"] = {piexif.GPSIFD.GPSLatitudeRef: b"N", piexif.GPSIFD.GPSLatitude: dms(lat),
                 piexif.GPSIFD.GPSLongitudeRef: b"E", piexif.GPSIFD.GPSLongitude: dms(lng)}
    return piexif.dump(ex)


def test_gps_and_scene_in_pipeline(received, event_time):
    data = jpeg(make_scene(3), 95, _gps_exif(*SEOUL))
    f = extract(data)
    assert abs(f["gps_coords"][0] - SEOUL[0]) < 1e-3 and abs(f["gps_coords"][1] - SEOUL[1]) < 1e-3
    r = pipeline.analyze(data, received_at=received, event_time=event_time, use_reverse=False, use_weather=False,
                         uploader_device="iPhone · Safari")
    assert r["scene"]["available"] and r["scene"]["place_basis"] == "사진 GPS 기록"
    assert r["scene"]["time_basis"] == "사진 촬영 기록"
    assert all(l["code"] not in ("sun", "weather") for l in r["decision"]["lines"])   # 점수에 안 들어감
    assert "device_uploader" in codes(r["decision"]["lines"])


def test_scene_without_location(received):
    data = jpeg(make_scene(4), 95)
    r = pipeline.analyze(data, received_at=received, use_reverse=False, use_weather=False)
    assert r["scene"]["available"] is False
