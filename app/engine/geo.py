"""Distance helpers and a small offline gazetteer for human-readable place hints."""
from __future__ import annotations

import math

# (label, lat, lng) — district/city centroids, approximate. Offline on purpose:
# no third-party geocoding call is needed to describe "near which district".
PLACES: list[tuple[str, float, float]] = [
    ("대전 중구", 36.3255, 127.4214), ("대전 동구", 36.3120, 127.4549),
    ("대전 서구", 36.3554, 127.3838), ("대전 유성구", 36.3623, 127.3563),
    ("대전 대덕구", 36.3467, 127.4156), ("대전 오월드", 36.2896, 127.3974),
    ("세종", 36.4800, 127.2890), ("청주", 36.6424, 127.4890), ("천안", 36.8151, 127.1139),
    ("서울 종로구", 37.5735, 126.9790), ("서울 중구", 37.5641, 126.9979),
    ("서울 마포구", 37.5663, 126.9019), ("서울 강남구", 37.5172, 127.0473),
    ("서울 송파구", 37.5145, 127.1059), ("서울 성북구", 37.5894, 127.0167),
    ("서울 영등포구", 37.5264, 126.8962), ("서울 강서구", 37.5509, 126.8495),
    ("인천", 37.4563, 126.7052), ("수원", 37.2636, 127.0286), ("성남", 37.4200, 127.1265),
    ("고양", 37.6584, 126.8320), ("용인", 37.2411, 127.1776), ("춘천", 37.8813, 127.7298),
    ("강릉", 37.7519, 128.8761), ("원주", 37.3422, 127.9202), ("전주", 35.8242, 127.1480),
    ("광주", 35.1595, 126.8526), ("목포", 34.8118, 126.3922), ("여수", 34.7604, 127.6622),
    ("대구", 35.8714, 128.6014), ("포항", 36.0190, 129.3435), ("안동", 36.5684, 128.7294),
    ("부산", 35.1796, 129.0756), ("울산", 35.5384, 129.3114), ("창원", 35.2280, 128.6811),
    ("제주", 33.4996, 126.5312),
]


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_place(lat: float, lng: float) -> tuple[str, float]:
    best = min(PLACES, key=lambda p: haversine_km(lat, lng, p[1], p[2]))
    return best[0], haversine_km(lat, lng, best[1], best[2])


def fmt_km(d: float) -> str:
    if d < 1:
        return f"{int(round(d * 1000, -1))}m"
    if d < 10:
        return f"{d:.1f}km"
    return f"{round(d):,}km"


def coarse(lat: float, lng: float) -> tuple[float, float]:
    """Round to ~1km grid for public pages (reporter privacy)."""
    return round(lat, 2), round(lng, 2)
