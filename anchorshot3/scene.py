"""현장 정보(참고): 촬영 시각·장소의 태양 위치와 그 지역 날씨. 판정·점수에는 넣지 않는다."""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone
from typing import Any

KST = timezone(timedelta(hours=9))
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_PAST_DAYS = 80   # 예보 API는 최근 약 3개월까지 과거 시각을 준다. 그보다 오래면 재분석(archive) API
HOURLY = "temperature_2m,precipitation,cloud_cover,weather_code"

DIRS = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]
WMO = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개(서리)",
    51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비", 56: "어는 이슬비", 57: "어는 이슬비",
    61: "약한 비", 63: "비", 65: "강한 비", 66: "어는 비", 67: "어는 비",
    71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "싸락눈",
    80: "약한 소나기", 81: "소나기", 82: "강한 소나기", 85: "약한 소낙눈", 86: "소낙눈",
    95: "뇌우", 96: "우박 동반 뇌우", 99: "우박 동반 뇌우",
}


def weather_enabled() -> bool:
    return os.environ.get("ANCHORSHOT_WEATHER", "1") != "0"


def compass(deg: float) -> str:
    return DIRS[int(((deg % 360) + 22.5) // 45) % 8]


def sun_position(when: datetime, lat: float, lng: float) -> tuple[float, float]:
    """(고도°, 방위°: 북=0 시계 방향). 천문 연감의 저정밀 식이라 오차는 0.1° 수준이다."""
    n = when.astimezone(timezone.utc).timestamp() / 86400.0 + 2440587.5 - 2451545.0
    L = (280.460 + 0.9856474 * n) % 360
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = math.radians(L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    eps = math.radians(23.439 - 0.0000004 * n)
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    dec = math.asin(math.sin(eps) * math.sin(lam))
    gmst = (280.46061837 + 360.98564736629 * n) % 360
    ha = math.radians(gmst + lng) - ra
    phi = math.radians(lat)
    alt = math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(ha))
    az = math.atan2(-math.sin(ha), math.tan(dec) * math.cos(phi) - math.sin(phi) * math.cos(ha))
    return math.degrees(alt), math.degrees(az) % 360


def sun_info(when: datetime, lat: float, lng: float) -> dict[str, Any]:
    alt, az = sun_position(when, lat, lng)
    out: dict[str, Any] = {"altitude": round(alt, 1), "azimuth": round(az, 1), "from": compass(az)}
    if alt <= -6:
        out["text"] = "해가 진 뒤(밤)입니다. 햇빛 그림자가 생기지 않습니다."
    elif alt <= 0:
        out["text"] = "해가 지평선 아래인 박명 시간입니다. 뚜렷한 그림자가 생기지 않습니다."
    else:
        ratio = 1 / math.tan(math.radians(alt))
        out.update(shadow_to=compass(az + 180), shadow_ratio=round(ratio, 2))
        out["text"] = (f"해는 {compass(az)}쪽 하늘, 높이 {alt:.0f}°입니다. 맑았다면 그림자는 {compass(az + 180)}쪽으로, "
                       f"물체 높이의 약 {ratio:.1f}배 길이로 생깁니다.")
    return out


def _fetch(lat: float, lng: float, when: datetime) -> dict[str, Any]:
    import httpx
    local = when.astimezone(KST)
    day = local.date()
    old = (datetime.now(KST).date() - day).days > FORECAST_PAST_DAYS
    params = {"latitude": lat, "longitude": lng, "start_date": (day - timedelta(days=1)).isoformat(),
              "end_date": day.isoformat(), "hourly": HOURLY, "timezone": "Asia/Seoul"}
    r = httpx.get(ARCHIVE_URL if old else FORECAST_URL, params=params, timeout=8)
    r.raise_for_status()
    return r.json()


def weather_from_response(j: dict[str, Any], when: datetime) -> dict[str, Any]:
    h = j.get("hourly") or {}
    times = h.get("time") or []
    target = when.astimezone(KST).replace(minute=0, second=0, microsecond=0, tzinfo=None).isoformat(timespec="minutes")
    if target not in times:
        return {"checked": False, "reason": "그 시각 자료 없음"}
    i = times.index(target)

    def at(key: str, k: int):
        v = h.get(key) or []
        return v[k] if 0 <= k < len(v) else None

    rain3 = [x for x in (at("precipitation", k) for k in range(i - 2, i + 1)) if x is not None]
    code = at("weather_code", i)
    return {
        "checked": True, "time": target, "grid": [j.get("latitude"), j.get("longitude")],
        "sky": WMO.get(code, f"코드 {code}") if code is not None else None,
        "temperature": at("temperature_2m", i), "cloud_cover": at("cloud_cover", i),
        "precipitation": at("precipitation", i), "precipitation_3h": round(sum(rain3), 1) if rain3 else None,
    }


def weather_info(when: datetime, lat: float, lng: float) -> dict[str, Any]:
    if not weather_enabled():
        return {"checked": False, "reason": "날씨 조회 꺼짐"}
    if when > datetime.now(timezone.utc) + timedelta(hours=1):
        return {"checked": False, "reason": "미래 시각"}
    # 외부로는 0.1° 격자(약 10km)로 뭉갠 좌표만 보낸다. 날씨 격자보다 세밀할 필요가 없다
    try:
        w = weather_from_response(_fetch(round(lat, 1), round(lng, 1), when), when)
    except Exception as e:
        return {"checked": False, "reason": f"날씨 조회 실패({type(e).__name__})"}
    if w.get("checked"):
        w["source"] = "Open-Meteo(기상 모델 격자값, 관측소 기록 아님)"
    return w


def info(when: datetime | None, when_basis: str, loc: dict[str, Any] | None, use_weather: bool = True) -> dict[str, Any]:
    if not when or not loc or loc.get("lat") is None or loc.get("lng") is None:
        missing = "시각" if not when else "장소"
        return {"available": False, "reason": f"{missing} 정보가 없어 현장 정보를 만들 수 없습니다."}
    lat, lng = float(loc["lat"]), float(loc["lng"])
    return {
        "available": True, "time": when.astimezone(KST).isoformat(timespec="minutes"), "time_basis": when_basis,
        "place_basis": loc.get("source", ""), "sun": sun_info(when, lat, lng),
        "weather": weather_info(when, lat, lng) if use_weather else {"checked": False, "reason": "날씨 조회 안 함"},
    }
