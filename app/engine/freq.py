"""Frequency-domain upsampling-artifact signal (GAN/디퓨전 격자무늬 참고 지표).

GAN·디퓨전 모델은 업샘플링 연산(transposed conv 등) 때문에 주파수
스펙트럼에 또렷한 격자무늬 피크가 남는 경우가 많다(Durall et al. 2020,
"Watch your Up-Convolution"). 실제 카메라 사진은 주파수가 올라갈수록
에너지가 매끄럽게 줄어드는데, 생성 이미지는 특정 주파수대에 비정상적인
돌출(peak)이 생긴다. noise.py와 같은 이유로 이 저장소엔 실제 생성 이미지
샘플이 없어 임계값을 실측 보정하지 못했으므로, 판정(ai_label 상태)에는
반영하지 않고 참고 수치만 남긴다.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

MAX_SIDE = 1024
PEAKINESS_ABOVE = 6.0  # 미보정 — 참고용 임계값


def _radial_profile(magnitude: np.ndarray) -> np.ndarray:
    h, w = magnitude.shape
    cy, cx = h // 2, w // 2
    y, x = np.indices((h, w))
    r = np.sqrt((x - cx) ** 2 + (y - cy) ** 2).astype(int)
    tbin = np.bincount(r.ravel(), magnitude.ravel())
    nr = np.bincount(r.ravel())
    return tbin / np.maximum(nr, 1)


def score(img: Image.Image) -> dict:
    """Return {'checked', 'peakiness', 'suspicious'}."""
    small = img.copy()
    small.thumbnail((MAX_SIDE, MAX_SIDE))
    gray = np.asarray(small.convert("L"), dtype=np.float32)
    spectrum = np.fft.fftshift(np.fft.fft2(gray))
    magnitude = np.log1p(np.abs(spectrum))
    profile = _radial_profile(magnitude)
    # 고주파대(바깥쪽 60~95%)만 본다 — 안쪽(저주파)은 자연 이미지도 에너지가 크다
    n = len(profile)
    hi = profile[int(n * 0.6):int(n * 0.95)]
    if hi.size < 4 or hi.mean() == 0:
        return {"checked": False, "peakiness": None, "suspicious": False}
    peakiness = float((hi.max() - hi.mean()) / (hi.std() + 1e-6))
    return {
        "checked": True,
        "peakiness": round(peakiness, 3),
        "suspicious": peakiness > PEAKINESS_ABOVE,
    }
