"""Planar tracking: KLT features on the device and its surroundings give a RANSAC homography that predicts
the quad in the next frame; edges.refine then locks the prediction to the bezel edges."""
import cv2
import numpy as np

from .edges import refine
from .geometry import apply, frame_overlap

MIN_OVERLAP = 0.002   # quad area fraction inside the frame below which the device counts as absent
LK = {"winSize": (31, 31), "maxLevel": 4,
      "criteria": (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 0.01)}


def ring_mask(shape, quad, grow=0.35, shrink=0.12):
    """Mask of the band around the quad: the quad grown by `grow` minus the quad shrunk by `shrink`
    (screen interiors carry reflections that move against the plane)."""
    c = quad.mean(0)
    m = np.zeros(shape, np.uint8)
    cv2.fillConvexPoly(m, np.int32(np.round(c + (quad - c) * (1 + grow))), 255)
    cv2.fillConvexPoly(m, np.int32(np.round(c + (quad - c) * (1 - shrink))), 0)
    return m


def klt_flow(g0, g1, quad):
    """Forward-backward checked KLT matches (p0, p1) of the plane around `quad`, or None."""
    pts = cv2.goodFeaturesToTrack(g0, 800, 0.003, 7, mask=ring_mask(g0.shape, quad), blockSize=7)
    if pts is None or len(pts) < 12:
        return None
    p1, st, _ = cv2.calcOpticalFlowPyrLK(g0, g1, pts, None, **LK)
    p0b, st2, _ = cv2.calcOpticalFlowPyrLK(g1, g0, p1, None, **LK)
    good = (st[:, 0] == 1) & (st2[:, 0] == 1) & (np.linalg.norm(pts - p0b, axis=2)[:, 0] < 0.5)
    return (pts[good, 0], p1[good, 0]) if good.sum() >= 12 else None


def _area(q):
    return abs(cv2.contourArea(np.float32(q)))


def predict(grays, i, j, quad, prev):
    """Quad in frame j predicted from frame i.

    A RANSAC homography of the KLT matches when it keeps the quad's area within 15 %; else the matches'
    median translation (few features near the frame edge make the homography unreliable); else
    constant velocity.
    """
    flow = klt_flow(grays[i], grays[j], quad)
    if flow is not None:
        h, inl = cv2.findHomography(flow[0], flow[1], cv2.RANSAC, 1.5, maxIters=4000, confidence=0.999)
        if h is not None and inl.sum() >= 10:
            q = apply(h, quad)
            if 0.85 < _area(q) / _area(quad) < 1.15:
                return q, "klt"
        return quad + np.median(flow[1] - flow[0], axis=0), "klt-shift"
    if prev is not None:
        return quad + (quad - prev), "velocity"
    return quad.copy(), "hold"


def run(grays, blurred, seed_frame, seed_quad, polarity):
    """Track from the seed frame both ways. Returns {frame: (quad, info)} for frames where it is in view."""
    w, h = grays[0].shape[1], grays[0].shape[0]
    quad, info = refine(blurred[seed_frame], seed_quad, polarity, bands=(30, 14, 6, 3), max_shift=60)
    out = {seed_frame: (quad, dict(info, source="seed"))}
    for step in (1, -1):
        cur, prev = quad, None
        j = seed_frame + step
        while 0 <= j < len(grays):
            pred, how = predict(grays, j - step, j, cur, prev)
            if frame_overlap(pred, w, h) < MIN_OVERLAP:
                break
            bands = (10, 4, 2) if how == "klt" else (18, 8, 3)
            new, inf = refine(blurred[j], pred, polarity, bands=bands, prev=cur)
            out[j] = (new, dict(inf, source=how))
            prev, cur = cur, new
            j += step
    return out


def smooth(track, half=3, deg=2):
    """Centred local-polynomial (Savitzky-Golay style) smoothing of every corner coordinate.

    Centred windows do not lag motion; at the ends of a visible run the window shrinks to what exists.
    """
    frames = sorted(track)
    arr = np.array([track[f][0] for f in frames])  # (n, 4, 2)
    out = np.empty_like(arr)
    idx = np.array(frames)
    for k in range(len(frames)):
        sel = np.abs(idx - idx[k]) <= half
        t = idx[sel] - idx[k]
        d = min(deg, sel.sum() - 1)
        v = np.vander(t, d + 1)
        coef, *_ = np.linalg.lstsq(v, arr[sel].reshape(sel.sum(), -1), rcond=None)
        out[k] = coef[-1].reshape(4, 2)
    return {f: out[k] for k, f in enumerate(frames)}
