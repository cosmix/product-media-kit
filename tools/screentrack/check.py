"""Accuracy measurements and the check contact sheet."""
import cv2
import numpy as np

from .edges import MIN_INLIERS, side_samples
from .geometry import sides

GREEN, MAGENTA = (60, 255, 60), (255, 60, 255)


def jitter(quads, w, h, half=6):
    """Max deviation (px) of any in-frame corner from a centred quadratic fit over +-half frames:
    motion removed, what is left is frame-to-frame jitter. `quads` is {frame: (4, 2)}; returns
    (max, frame). Off-frame corners are extrapolations and are left out."""
    frames = np.array(sorted(quads))
    arr = np.array([quads[f] for f in frames]).reshape(len(frames), -1)
    worst, at = 0.0, None
    for k in range(len(frames)):
        sel = np.abs(frames - frames[k]) <= half
        if sel.sum() < 5:
            continue
        t = frames[sel] - frames[k]
        coef, *_ = np.linalg.lstsq(np.vander(t, 3), arr[sel], rcond=None)
        dev = np.abs(arr[k] - coef[-1]).reshape(4, 2)
        q = arr[k].reshape(4, 2)
        inside = (q[:, 0] >= 0) & (q[:, 0] < w) & (q[:, 1] >= 0) & (q[:, 1] < h)
        if not inside.any():
            continue
        d = float(np.hypot(dev[:, 0], dev[:, 1])[inside].max())
        if d > worst:
            worst, at = d, int(frames[k])
    return worst, at


def lock(blurred, refs, polarity):
    """Per frame, the largest per-side median offset (px) of the image edge from the final tracked side.

    A sliding corner shows up as a side whose edge evidence sits off the line. Returns
    (max, 95th percentile, worst frame, {frame: offset}).
    """
    per = {}
    for f, quad in refs.items():
        offs = []
        for a, b in sides(quad):
            pts, st, _ = side_samples(blurred[f], a, b, polarity, band=5)
            keep = st > max(0.25 * (st.max() if len(st) else 0), 1.0)
            if keep.sum() < MIN_INLIERS:
                continue
            d = (b - a) / np.linalg.norm(b - a)
            dist = (pts[keep] - a) @ np.array([d[1], -d[0]])
            offs.append(abs(float(np.median(dist))))
        if offs:
            per[f] = max(offs)
    if not per:
        return None, None, None, per
    vals = np.array(list(per.values()))
    worst = max(per, key=per.get)
    return float(vals.max()), float(np.percentile(vals, 95)), worst, per


def _poly(img, quad, color, scale=1.0, off=(0, 0)):
    p = np.int32(np.round(((quad - off) * scale + (scale - 1) / 2) * 16))
    cv2.polylines(img, [p], True, color, 1, cv2.LINE_AA, shift=4)


def _crop(frame, quads, corner, size=160):
    """200% crop around `corner` with the quads drawn at sub-pixel precision."""
    h, w = frame.shape[:2]
    x0 = int(np.clip(round(corner[0]) - size // 2, 0, w - size))
    y0 = int(np.clip(round(corner[1]) - size // 2, 0, h - size))
    big = cv2.resize(frame[y0:y0 + size, x0:x0 + size], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    for q, c in quads:
        _poly(big, q, c, 2.0, (x0, y0))
    return big


def sheet(frames, screens, refs, path, label):
    """8 frames with the quads outlined, then 200% crops of two in-frame corners on 3 frames."""
    vis = sorted(screens)
    h, w = frames[0].shape[:2]
    picks = [vis[round(i)] for i in np.linspace(0, len(vis) - 1, 8)]
    tiles = []
    for f in picks:
        img = frames[f].copy()
        _poly(img, refs[f], MAGENTA)
        _poly(img, screens[f], GREEN)
        cv2.putText(img, f"{label} f{f}", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3)
        tiles.append(cv2.resize(img, (480, 270), interpolation=cv2.INTER_AREA))
    rows = [np.hstack(tiles[:4]), np.hstack(tiles[4:])]
    crops = []
    for f in [vis[len(vis) // 6], vis[len(vis) // 2], vis[5 * len(vis) // 6]]:
        inside = [i for i in range(4) if 0 <= screens[f][i][0] < w and 0 <= screens[f][i][1] < h]
        pair = [i for i in (0, 2) if i in inside] or inside
        pair = (pair + [i for i in inside if i not in pair])[:2]
        for i in pair:
            c = _crop(frames[f], [(refs[f], MAGENTA), (screens[f], GREEN)], screens[f][i])
            cv2.putText(c, f"f{f} c{i}", (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
            crops.append(c)
    while len(crops) < 6:
        crops.append(np.zeros((320, 320, 3), np.uint8))
    strip = np.hstack(crops)
    strip = np.hstack([strip, np.zeros((320, 1920 - strip.shape[1], 3), np.uint8)])
    cv2.imwrite(str(path), np.vstack(rows + [strip]))
