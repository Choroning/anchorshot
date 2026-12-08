"""Estimate JPEG quality from the luminance quantization table.

Uses the IJG (libjpeg) scaling relationship: a quality-Q encoder scales the
standard luminance table by S = 5000/Q (Q<50) or S = 200-2Q (Q>=50) percent.
We invert that from the ratio of the file's table sum to the standard sum.
The result is a factual estimate of the encoder setting, not a probability.
"""
from __future__ import annotations

STD_LUMINANCE = [
    16, 11, 10, 16, 24, 40, 51, 61,
    12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56,
    14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77,
    24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101,
    72, 92, 95, 98, 112, 100, 103, 99,
]
_STD_SUM = sum(STD_LUMINANCE)


def estimate_quality(quantization: dict | None) -> int | None:
    """Return an integer 1..100 estimate, or None when no tables are present."""
    if not quantization:
        return None
    table = quantization.get(0)
    if table is None:
        table = next(iter(quantization.values()), None)
    if not table or len(table) < 64:
        return None
    s = sum(table[:64]) * 100.0 / _STD_SUM
    if s <= 0:
        return 100
    if s <= 100:
        q = (200.0 - s) / 2.0
    else:
        q = 5000.0 / s
    return max(1, min(100, round(q)))
