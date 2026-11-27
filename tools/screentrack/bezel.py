"""Bezel measurement: where the active display starts inside the tracked outer edge of the device."""
import cv2
import numpy as np

from .geometry import UNIT, homography

RW, RH = 1600, 1000   # rectified canvas; insets are fractions, so its aspect does not matter


def rectify(img, quad, size=(RW, RH)):
    """`img` warped so that `quad` fills a size[0] x size[1] canvas."""
    w, h = size
    hom = homography(quad, UNIT * [w, h])
    return cv2.warpPerspective(img, hom, (w, h), flags=cv2.INTER_LINEAR)


def _edge_in(profile, lo, hi):
    """Index of the strongest intensity step in profile[lo:hi], sub-pixel."""
    g = np.abs(np.gradient(cv2.GaussianBlur(profile.reshape(1, -1), (0, 0), 1.5).ravel()))
    i = lo + int(g[lo:hi].argmax())
    if 0 < i < len(g) - 1:
        den = g[i - 1] - 2 * g[i] + g[i + 1]
        if abs(den) > 1e-9:
            return i + 0.5 * (g[i - 1] - g[i + 1]) / den
    return float(i)


def measure_inset(gray, quad, max_frac=0.12, skip=0.008):
    """Fractional (left, top, right, bottom) inset of the display edge inside the outer quad.

    Averages rectified rows/columns over the middle half of each side, then takes the strongest step
    between `skip` (the outer edge's own blur) and `max_frac` of the side length.
    """
    r = rectify(gray.astype(np.float32), quad)
    mid_r, mid_c = slice(RH // 4, 3 * RH // 4), slice(RW // 4, 3 * RW // 4)
    cols, rows = r[mid_r].mean(0), r[:, mid_c].mean(1)
    lo_w, hi_w = int(skip * RW), int(max_frac * RW)
    lo_h, hi_h = int(skip * RH), int(max_frac * RH)
    left = _edge_in(cols, lo_w, hi_w) / RW
    right = _edge_in(cols[::-1].copy(), lo_w, hi_w) / RW
    top = _edge_in(rows, lo_h, hi_h) / RH
    bottom = _edge_in(rows[::-1].copy(), lo_h, hi_h) / RH
    return [float(left), float(top), float(right), float(bottom)]
