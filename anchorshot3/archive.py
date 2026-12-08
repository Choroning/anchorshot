"""사진 보관소: 정확 지문(SHA-256), 근사 지문(pHash, 좌우 반전 포함), 부분 특징(ORB 특징점 + RANSAC)으로
재유포·합성 원재료를 찾는다.

외부 사진은 지문과 특징만 저장할 수 있다(store_file=False).
"""
from __future__ import annotations

import io
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import imagehash
import numpy as np
from PIL import Image, ImageOps

FEATURE_SIDE = 1024
ORB_FEATURES = 3000
GRID = 4                 # 특징점을 4×4 구역에서 고르게 뽑는다
NEAR_PHASH = 10          # 64비트 중 이 이하면 같은 사진(재압축·리사이즈)으로 본다
# 단순 도형 그림끼리 일치점 15–17개가 우연히 맞는 오탐을 확인해 기준을 올렸다
MIN_INLIERS = 30
CROSS_INLIERS = 20
MIN_INLIER_RATIO = 0.25  # 좋은 대응점 중 같은 변환에 맞는 비율
MIN_COVER = 0.005        # 일치 영역이 이보다 작으면 점이 한곳에 몰린 우연한 일치로 본다
SCALE_RANGE = (0.2, 5.0)  # 변환 행렬의 배율이 이 밖이면 버린다
RATIO = 0.75
WHOLE_COVER = 0.8        # 일치 영역이 사진의 이 비율 이상이면 사진 전체가 같은 것으로 본다
SAME_PHOTO_COVER = 0.7   # 양쪽 모두 이 이상 맞으면 같은 사진의 편집본
DONOR_COVER = 0.15       # 이보다 작은 조각만 맞으면 합성 원재료, 그 이상 겹치면 같은 장면의 다른 촬영 후보

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY,
  sha256 TEXT, phash TEXT, phash_flip TEXT,
  kind TEXT,            -- report(제보) | external(외부 공개 사진) | fake(데스크가 가짜로 등록한 사진)
  event_id TEXT, reporter TEXT, label TEXT, source TEXT,
  first_seen TEXT,      -- 받은 시각 또는 외부 게시 시각
  path TEXT, w INTEGER, h INTEGER,
  kp BLOB, desc BLOB
);
CREATE INDEX IF NOT EXISTS idx_sha ON photos(sha256);
"""


def _norm(img: Image.Image) -> Image.Image:
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    return img.convert("RGB")


def features(img: Image.Image) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    """긴 변 1024px로 줄인 회색조 영상의 ORB 특징점 좌표(원본 비율로 되돌림)와 기술자."""
    g = np.array(img.convert("L"))
    h, w = g.shape
    s = min(1.0, FEATURE_SIDE / max(h, w))
    if s < 1.0:
        g = cv2.resize(g, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    # 구역별로 고르게 뽑는다. 사진 전체에서 강한 점만 고르면 무늬 많은 배경이 점을 다 가져가
    # 합성으로 붙인 작은 조각에 점이 남지 않는다(17쪽판 합성 세트에서 일치점 0–11개)
    gh, gw = g.shape[:2]
    per = max(ORB_FEATURES // (GRID * GRID), 20)
    orb = cv2.ORB_create(nfeatures=per, edgeThreshold=15, patchSize=31)
    kps = []
    for i in range(GRID):
        for j in range(GRID):
            mask = np.zeros_like(g)
            mask[i * gh // GRID:(i + 1) * gh // GRID, j * gw // GRID:(j + 1) * gw // GRID] = 255
            kps += list(orb.detect(g, mask))
    kps, desc = cv2.ORB_create(nfeatures=ORB_FEATURES, edgeThreshold=15, patchSize=31).compute(g, kps)
    if desc is None or not kps:
        return np.zeros((0, 2), np.float32), np.zeros((0, 32), np.uint8), (w, h)
    xy = np.array([k.pt for k in kps], np.float32) / s
    return xy, desc, (w, h)


@dataclass
class Match:
    photo_id: int
    kind: str
    relation: str          # exact | near | crop | partial | scene
    event_id: str | None
    reporter: str | None
    label: str | None
    source: str | None
    first_seen: str | None
    detail: str
    cover_query: float = 1.0
    cover_archive: float = 1.0


def _hull_cover(pts: np.ndarray, w: int, h: int) -> float:
    if len(pts) < 3:
        return 0.0
    hull = cv2.convexHull(pts.astype(np.float32))
    return float(cv2.contourArea(hull)) / float(max(w * h, 1))


def _geo_match(q_xy, q_desc, q_wh, a_xy, a_desc, a_wh) -> tuple[int, float, float]:
    if len(q_desc) < 8 or len(a_desc) < 8:
        return 0, 0.0, 0.0
    bf = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = bf.knnMatch(q_desc, a_desc, k=2)
    good = [m for m, *rest in pairs if rest and m.distance < RATIO * rest[0].distance]
    if len(good) < 8:
        return len(good), 0.0, 0.0
    src = np.float32([q_xy[m.queryIdx] for m in good])
    dst = np.float32([a_xy[m.trainIdx] for m in good])
    # 붙여 넣은 조각은 확대·회전·이동만 된다. 4자유도 닮음 변환을 먼저 맞추고, 모자라면(다른 각도의 같은 장면)
    # 원근까지 맞추는 호모그래피로 넘어간다. 작은 조각에서는 호모그래피가 엉뚱한 원근을 맞춰 일치를 놓쳤다
    M, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=5.0)
    if M is not None and mask is not None and int(mask.sum()) >= MIN_INLIERS:
        H = np.vstack([M, [0.0, 0.0, 1.0]])
    else:
        H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if H is None or mask is None:
        return 0, 0.0, 0.0
    det = float(np.linalg.det(H[:2, :2]))
    if not (SCALE_RANGE[0] ** 2 <= det <= SCALE_RANGE[1] ** 2):
        return 0, 0.0, 0.0
    inl = mask.ravel().astype(bool)
    n = int(inl.sum())
    if n / len(good) < MIN_INLIER_RATIO:
        return 0, 0.0, 0.0
    cq, ca = _hull_cover(src[inl], *q_wh), _hull_cover(dst[inl], *a_wh)
    if cq < MIN_COVER or ca < MIN_COVER:
        return 0, 0.0, 0.0
    if _aligned(H, q_wh, a_wh):
        return n, 1.0, 1.0   # 크기만 다른 같은 사진: 특징점 분포와 상관없이 전체 일치로 본다
    return n, cq, ca


def _aligned(H, q_wh, a_wh, tol: float = 0.05) -> bool:
    """변환이 '두 사진 크기 비율만큼의 확대·축소'뿐이면(회전·이동·원근 없음) 같은 사진의 편집·크기 변경본이다.
    실제 합성 사진은 특징점이 무늬 많은 곳에 몰려 겹친 넓이가 46%로 나와, 넓이만으로는 가를 수 없었다."""
    sx, sy = a_wh[0] / q_wh[0], a_wh[1] / q_wh[1]
    if abs(H[0, 0] - sx) > tol * sx or abs(H[1, 1] - sy) > tol * sy:
        return False
    if abs(H[0, 1]) > tol * sx or abs(H[1, 0]) > tol * sy:
        return False
    if abs(H[0, 2]) > 0.02 * a_wh[0] or abs(H[1, 2]) > 0.02 * a_wh[1]:
        return False
    return abs(H[2, 0]) < 1e-4 and abs(H[2, 1]) < 1e-4


class Archive:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        (self.root / "files").mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "archive.db")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def add(self, data: bytes, *, kind: str, first_seen: str | None, event_id: str | None = None,
            reporter: str | None = None, label: str | None = None, source: str | None = None,
            store_file: bool = True, sha256: str | None = None) -> int:
        img = _norm(Image.open(io.BytesIO(data)))
        xy, desc, (w, h) = features(img)
        import hashlib
        sha = sha256 or hashlib.sha256(data).hexdigest()
        cur = self.db.execute(
            "INSERT INTO photos(sha256,phash,phash_flip,kind,event_id,reporter,label,source,first_seen,path,w,h,kp,desc)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sha, str(imagehash.phash(img)), str(imagehash.phash(ImageOps.mirror(img))), kind, event_id, reporter,
             label, source, first_seen, None, w, h, xy.tobytes(), desc.tobytes()))
        pid = cur.lastrowid
        if store_file:
            p = self.root / "files" / f"{pid}_{sha[:12]}.bin"
            p.write_bytes(data)
            self.db.execute("UPDATE photos SET path=? WHERE id=?", (str(p), pid))
        self.db.commit()
        return pid

    def search(self, data: bytes, img: Image.Image | None = None, sha256: str | None = None) -> list[Match]:
        import hashlib
        img = _norm(img or Image.open(io.BytesIO(data)))
        sha = sha256 or hashlib.sha256(data).hexdigest()
        ph, phf = imagehash.phash(img), imagehash.phash(ImageOps.mirror(img))
        q_xy, q_desc, q_wh = features(img)
        out: list[Match] = []
        rows = self.db.execute("SELECT id,sha256,phash,kind,event_id,reporter,label,source,first_seen,w,h,kp,desc FROM photos")
        for (pid, a_sha, a_ph, kind, ev, rep, label, src, seen, w, h, kp, desc) in rows:
            base = dict(photo_id=pid, kind=kind, event_id=ev, reporter=rep, label=label, source=src, first_seen=seen)
            if a_sha == sha:
                out.append(Match(relation="exact", detail="바이트까지 같은 파일", **base))
                continue
            a = imagehash.hex_to_hash(a_ph)
            d = min(ph - a, phf - a)
            if d <= NEAR_PHASH:
                out.append(Match(relation="near", detail=f"pHash 거리 {d}/64(재압축·리사이즈·반전된 같은 사진)", **base))
                continue
            a_xy = np.frombuffer(kp, np.float32).reshape(-1, 2)
            a_desc = np.frombuffer(desc, np.uint8).reshape(-1, 32)
            n, cq, ca = _geo_match(q_xy, q_desc, q_wh, a_xy, a_desc, (w, h))
            if n >= MIN_INLIERS:
                if cq >= SAME_PHOTO_COVER and ca >= SAME_PHOTO_COVER:
                    # 합성의 바탕이 된 사진처럼 양쪽 대부분이 맞으면 같은 사진의 편집·크기 변경본이다
                    out.append(Match(relation="near", cover_query=cq, cover_archive=ca,
                                     detail=f"같은 사진의 편집·크기 변경본(일치점 {n}개, 양쪽 {cq:.0%}·{ca:.0%})", **base))
                elif cq >= WHOLE_COVER:
                    out.append(Match(relation="crop", cover_query=cq, cover_archive=ca,
                                     detail=f"보관소 사진의 일부를 잘라 낸 사진(일치점 {n}개, 보관소 사진의 {ca:.0%})", **base))
                else:
                    out.append(Match(relation="partial", cover_query=cq, cover_archive=ca,
                                     detail=f"이 사진의 {cq:.0%} 영역이 보관소 사진과 일치(일치점 {n}개)", **base))
            elif n >= CROSS_INLIERS:
                out.append(Match(relation="scene", cover_query=cq, cover_archive=ca,
                                 detail=f"같은 장면 일부가 일치(일치점 {n}개)", **base))
        return out


def _dt(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def evaluate(matches: list[Match], *, event_id: str | None,
             event_time: datetime | None) -> tuple[list[dict], list[dict]]:
    """보관소 대조 결과를 결정 근거와 가감점 항목으로 바꾼다."""
    decisive: list[dict] = []
    items: list[dict] = []
    for m in matches:
        same_photo = m.relation in ("exact", "near", "crop")
        seen = _dt(m.first_seen)
        if m.kind == "fake" and m.relation in ("exact", "near", "crop", "partial"):
            decisive.append({"code": "fake_list", "label": "가짜로 등록된 사진과 일치",
                             "detail": f"{m.label or '등록 가짜'}({m.source or '출처 미기재'}) · {m.detail}"})
            continue
        if same_photo and event_time and seen and seen < event_time:
            decisive.append({"code": "before_event", "label": "사건 전에 이미 있던 사진",
                             "detail": f"보관소 기록 {m.first_seen}({m.source or m.kind}) · {m.detail}"})
            continue
        same_event = bool(event_id) and m.event_id == event_id
        small_piece = m.relation == "partial" and m.cover_query < DONOR_COVER
        if m.relation == "partial" and (small_piece or not same_event):
            decisive.append({"code": "donor", "label": "다른 사진의 일부가 들어 있음(합성 원재료)",
                             "detail": f"보관소 #{m.photo_id}({m.source or m.kind}, {m.first_seen}) · {m.detail}"})
            continue
        if same_photo:
            items.append({"code": "seen_before", "label": "보관소에 같은 사진이 있음", "points": 0, "kind": "참고",
                          "detail": f"보관소 #{m.photo_id}({m.kind}, {m.first_seen}) · {m.detail}"})
        elif m.relation == "scene":
            # 결정 근거로 쓰기엔 약하지만 데스크가 두 사진을 직접 비교해 볼 만한 일치
            items.append({"code": "weak_match", "label": "보관소 사진과 일부가 약하게 일치(직접 비교 필요)", "points": 0,
                          "kind": "참고", "detail": f"보관소 #{m.photo_id}({m.kind}, {m.first_seen}) · {m.detail}"})
    return decisive, items

