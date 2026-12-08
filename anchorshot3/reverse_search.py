"""역이미지 검색: Google Cloud Vision Web Detection으로 같은 사진이 올라온 페이지를 찾고,
각 페이지의 게시 시각을 메타 태그에서 읽어 가장 이른 게시를 고른다.

GOOGLE_VISION_API_KEY가 없으면 검사하지 않는다. Vision API는 페이지 게시 시각을 주지 않으므로
페이지를 직접 열어 article:published_time·JSON-LD datePublished·<time datetime>을 찾는다.
"""
from __future__ import annotations

import base64
import os
import re
from datetime import datetime, timezone
from typing import Any

VISION_URL = "https://vision.googleapis.com/v1/images:annotate"
MAX_PAGES = 8

_DATE_PATTERNS = [
    r'<meta[^>]+property=["\']article:published_time["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']article:published_time["\']',
    r'<meta[^>]+name=["\'](?:pubdate|publishdate|date|DC\.date\.issued)["\'][^>]+content=["\']([^"\']+)',
    r'"datePublished"\s*:\s*"([^"]+)"',
    r'<time[^>]+datetime=["\']([^"\']+)',
]


def enabled() -> bool:
    return bool(os.environ.get("GOOGLE_VISION_API_KEY"))


def parse_date(s: str) -> datetime | None:
    s = s.strip().replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            d = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s[:10], fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def page_date(html: str) -> datetime | None:
    found = []
    for pat in _DATE_PATTERNS:
        for m in re.finditer(pat, html, re.I):
            d = parse_date(m.group(1))
            if d:
                found.append(d)
    return min(found) if found else None


def web_detection(data: bytes, client=None) -> dict[str, Any]:
    if not enabled():
        return {"checked": False, "reason": "GOOGLE_VISION_API_KEY 없음"}
    import httpx
    from .facts import strip_metadata
    clean = strip_metadata(data)
    if not clean:
        return {"checked": False, "reason": "메타데이터를 떼지 못해 보내지 않음"}
    client = client or httpx.Client(timeout=20)
    body = {"requests": [{"image": {"content": base64.b64encode(clean[0]).decode()},
                          "features": [{"type": "WEB_DETECTION", "maxResults": 20}]}]}
    try:
        r = client.post(VISION_URL, params={"key": os.environ["GOOGLE_VISION_API_KEY"]}, json=body)
    except Exception as e:
        return {"checked": False, "reason": type(e).__name__}
    if r.status_code != 200:
        return {"checked": False, "reason": f"HTTP {r.status_code}"}
    wd = ((r.json().get("responses") or [{}])[0]).get("webDetection") or {}
    pages = [{"url": p.get("url"), "title": p.get("pageTitle"),
              "full": bool(p.get("fullMatchingImages")), "partial": bool(p.get("partialMatchingImages"))}
             for p in wd.get("pagesWithMatchingImages") or []]
    return {"checked": True, "full_matches": len(wd.get("fullMatchingImages") or []),
            "partial_matches": len(wd.get("partialMatchingImages") or []), "pages": pages}


def search(data: bytes, client=None) -> dict[str, Any]:
    res = web_detection(data, client)
    if not res.get("checked"):
        return res
    import httpx
    client = client or httpx.Client(timeout=10, follow_redirects=True)
    dated = []
    for p in [p for p in res["pages"] if p["full"]][:MAX_PAGES]:
        try:
            html = client.get(p["url"]).text
        except Exception:
            continue
        d = page_date(html)
        if d:
            dated.append({**p, "published": d.isoformat()})
    dated.sort(key=lambda x: x["published"])
    res["dated_pages"] = dated
    res["earliest"] = dated[0] if dated else None
    return res


def evaluate(res: dict[str, Any], event_time: datetime | None, web_source: bool) -> tuple[list[dict], list[dict]]:
    decisive: list[dict] = []
    items: list[dict] = []
    if not res.get("checked"):
        return decisive, items
    e = res.get("earliest")
    if e and event_time and datetime.fromisoformat(e["published"]) < event_time:
        decisive.append({"code": "web_before_event", "label": "사건 전에 인터넷에 이미 있던 사진",
                         "detail": f"{e['published']} {e.get('title') or ''} {e['url']}"})
    elif e and web_source:
        items.append({"code": "origin_found", "label": "원출처 후보를 찾음", "points": 5, "kind": "보강",
                      "detail": f"가장 이른 게시 {e['published']} {e['url']}"})
    if any(p["full"] for p in res.get("pages") or []) and not e:
        items.append({"code": "web_seen", "label": "같은 사진이 올라온 페이지가 있음(게시 시각 미확인)", "points": 0,
                      "kind": "참고", "detail": f"{sum(p['full'] for p in res['pages'])}곳"})
    # 사진 전체가 아니라 일부만 맞는 페이지는 합성에 쓰인 원재료 후보다. 데스크가 나란히 놓고 본다
    partial = [p for p in res.get("pages") or [] if p["partial"] and not p["full"]][:3]
    if partial:
        items.append({"code": "web_partial", "label": "사진 일부가 인터넷의 다른 사진과 일치(합성 원재료 후보)",
                      "points": 0, "kind": "참고", "detail": " · ".join(p["url"] for p in partial)})
    return decisive, items
