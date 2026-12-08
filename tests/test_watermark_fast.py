"""공개 워터마크 빠른 판독이 imwatermark 라이브러리 판독과 비트 단위로 같은지 확인한다(NFR-4 접수 시간 단축의 회귀 시험)."""
import numpy as np
import pytest

from anchorshot3.provenance import SDXL_BITS, dwtdct_bits, read_open_watermark
from conftest import scene

imwatermark = pytest.importorskip("imwatermark")
from imwatermark import WatermarkDecoder, WatermarkEncoder  # noqa: E402


def bgr_of(img):
    return np.array(img.convert("RGB"))[:, :, ::-1].copy()


def embedded(img, kind, payload):
    enc = WatermarkEncoder()
    enc.set_watermark(kind, payload)
    return enc.encode(bgr_of(img), "dwtDct")


CASES = [
    ("plain", lambda: bgr_of(scene(41, 1203, 917))),                      # 4의 배수가 아닌 크기
    ("sdxl", lambda: embedded(scene(42, 1024, 1024), "bits", SDXL_BITS)),
    ("sdv2", lambda: embedded(scene(43, 768, 768), "bytes", b"SDV2")),
]


@pytest.mark.parametrize("name,make", CASES, ids=[c[0] for c in CASES])
def test_fast_bits_equal_library(name, make):
    bgr = make()
    fast = dwtdct_bits(bgr, [48, 32, 136])
    assert list(fast[48]) == list(WatermarkDecoder("bits", 48).decode(bgr, "dwtDct"))
    for n in (32, 136):
        lib = WatermarkDecoder("bytes", n).decode(bgr, "dwtDct")
        assert bytes(np.packbits(fast[n])[:n // 8]) == lib


def library_read(img):
    """바꾸기 전 판독(판독기마다 라이브러리 decode)과 같은 절차."""
    from anchorshot3.provenance import WM_READERS
    bgr = bgr_of(img)
    for name, kind, length, expect, min_match in WM_READERS:
        got = WatermarkDecoder(kind, length).decode(bgr, "dwtDct")
        if kind == "bits":
            match = sum(int(a) == b for a, b in zip(got, expect))
            if match >= min_match:
                return {"checked": True, "found": name, "match": f"{match}/{length}"}
        elif got == expect:
            return {"checked": True, "found": name}
    return {"checked": True, "found": None}


def test_reader_result_unchanged():
    from PIL import Image
    imgs = [Image.fromarray(embedded(scene(44, 1024, 1024), "bits", SDXL_BITS)[:, :, ::-1]),
            Image.fromarray(embedded(scene(45, 768, 768), "bytes", b"SDV2")[:, :, ::-1]),
            scene(46, 1024, 768)]
    for img in imgs:
        assert read_open_watermark(img) == library_read(img)
    assert read_open_watermark(imgs[0])["found"] == "Stable Diffusion XL 기본 워터마크"
