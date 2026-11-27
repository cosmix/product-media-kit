"""Sub-pixel edge refinement of a tracked quad: sample intensity profiles across each side, take the signed
gradient peak with polarity, fit a robust line per side and intersect the lines for the corners."""
import cv2
import numpy as np

from .geometry import corners_from_lines, sides

STEP = 0.5          # profile sampling step along the side normal, px
END_MARGIN = 0.12   # fraction of each side skipped at both ends (rounded corners)
MIN_INLIERS = 10


def side_samples(gray, a, b, polarity, band, n=72):
    """Edge points found across side a->b: (points (k, 2), strengths (k,), spreads (k,)).

    `polarity` is +1 when the inside of the quad is darker than the outside, -1 when brighter. Only
    profiles fully inside the frame are used, so a side that leaves the frame yields fewer samples.
    """
    h, w = gray.shape
    d = (b - a) / np.linalg.norm(b - a)
    nrm = np.array([d[1], -d[0]])  # outward for a clockwise quad in image coordinates
    t = np.linspace(END_MARGIN, 1 - END_MARGIN, n)
    s = np.arange(-band, band + STEP / 2, STEP)
    pts = a + np.outer(t, b - a)
    mx = (pts[:, 0:1] + s * nrm[0]).astype(np.float32)
    my = (pts[:, 1:2] + s * nrm[1]).astype(np.float32)
    ok = ((mx >= 1) & (mx <= w - 2) & (my >= 1) & (my <= h - 2)).all(axis=1)
    if ok.sum() < MIN_INLIERS:
        return np.empty((0, 2)), np.empty(0), np.empty(0)
    prof = cv2.remap(gray, mx[ok], my[ok], cv2.INTER_LINEAR)
    g = np.gradient(prof, STEP, axis=1) * polarity
    i = np.clip(g.argmax(axis=1), 1, len(s) - 2)
    r = np.arange(len(i))
    g0, g1, g2 = g[r, i - 1], g[r, i], g[r, i + 1]
    den = g0 - 2 * g1 + g2
    with np.errstate(divide="ignore", invalid="ignore"):
        off = np.where(np.abs(den) > 1e-9, 0.5 * (g0 - g2) / den, 0.0).clip(-1, 1)
    pos = s[i] + off * STEP
    spread = _spread(g, s, i, pos)
    return pts[ok] + pos[:, None] * nrm, g1, spread


def _spread(g, s, peak, pos, floor=0.15):
    """Per-profile standard deviation (px) of the gradient's main lobe: the contiguous run around the
    peak where the gradient stays above `floor` of the peak. Neighbouring edges and noise outside
    the lobe do not inflate it; a motion-blur box (flat-topped gradient) stays inside it."""
    cols = np.arange(g.shape[1])[None, :]
    below = g < floor * g[np.arange(len(peak)), peak][:, None]
    left = np.where(below & (cols < peak[:, None]), cols, -1).max(axis=1)
    right = np.where(below & (cols > peak[:, None]), cols, g.shape[1]).min(axis=1)
    lobe = (cols > left[:, None]) & (cols < right[:, None])
    gp = np.where(lobe, g, 0)
    dist = s[None, :] - pos[:, None]
    return np.sqrt((gp * dist ** 2).sum(axis=1) / (gp.sum(axis=1) + 1e-9))


def fit_line(pts, wts, iters=10):
    """Robust total-least-squares line (centroid, unit direction) with Tukey reweighting.

    Returns (line, inlier mask, residuals) or None when too few inliers remain.
    """
    if len(pts) < MIN_INLIERS:
        return None
    w = wts.astype(np.float64).copy()
    for _ in range(iters):
        c = (pts * w[:, None]).sum(0) / w.sum()
        q = pts - c
        cov = (q * w[:, None]).T @ q
        d = np.linalg.eigh(cov)[1][:, 1]
        res = q @ np.array([-d[1], d[0]])
        scale = max(1.4826 * np.median(np.abs(res)), 0.35)
        u = res / (4.685 * scale)
        w = wts * np.where(np.abs(u) < 1, (1 - u * u) ** 2, 0)
        if (w > 0).sum() < MIN_INLIERS:
            return None
    inl = w > 0
    return (c, d), inl, res


def _fit_sides(gray, quad, polarity, band):
    """Robust line per side, None where the side has too little edge evidence; plus stats."""
    lines, counts, resid = [], [], []
    for a, b in sides(quad):
        pts, st, _ = side_samples(gray, a, b, polarity, band)
        keep = st > max(0.25 * (st.max() if len(st) else 0), 1.0)
        fit = fit_line(pts[keep], st[keep]) if keep.sum() else None
        if fit is None:
            lines.append(None)
            counts.append(0)
            continue
        (c, d), inl, res = fit
        lines.append((c, d if d @ (b - a) > 0 else -d))
        counts.append(int(inl.sum()))
        resid.append(np.median(np.abs(res[inl])))
    return lines, counts, resid


def side_spreads(gray, quad, polarity, band=14):
    """Median edge spread (px) per side of a final quad, None where a side has too little evidence.

    Measured with a wide profile so that motion blur (a box of the motion's length) is not cut off."""
    out = []
    for a, b in sides(quad):
        _, st, sp = side_samples(gray, a, b, polarity, band)
        keep = st > max(0.25 * (st.max() if len(st) else 0), 1.0)
        out.append(float(np.median(sp[keep])) if keep.sum() >= MIN_INLIERS else None)
    return out


def _fill_missing(lines, quad, prev):
    """Replace unfit sides by the previous frame's sides moved rigidly.

    The translation is solved from the normal offsets of the fitted sides, regularised towards the
    prediction's own mean displacement, so a side that has left the frame keeps the device's shape
    instead of following an extrapolated homography that is poorly constrained on that side.
    """
    ref = prev if prev is not None else quad
    t0 = (quad - ref).mean(0)
    rows, rhs = [np.sqrt(0.05) * np.eye(2)], [np.sqrt(0.05) * t0]
    for line, (a, b) in zip(lines, sides(ref)):
        if line is None:
            continue
        c, d = line
        n = np.array([-d[1], d[0]])
        rows.append(n[None, :])
        rhs.append(np.array([n @ (c - (a + b) / 2)]))
    t = np.linalg.lstsq(np.vstack(rows), np.concatenate(rhs), rcond=None)[0]
    out = []
    for line, (a, b) in zip(lines, sides(ref)):
        out.append(line if line is not None else ((a + b) / 2 + t, (b - a) / np.linalg.norm(b - a)))
    return out


def _shift(new, old, shape):
    """Largest corner move among corners inside the frame; off-frame corners swing with small rotations
    of long extrapolated lines and say nothing about a bad fit."""
    h, w = shape
    inside = (old[:, 0] > -20) & (old[:, 0] < w + 20) & (old[:, 1] > -20) & (old[:, 1] < h + 20)
    if not inside.any():
        return 0.0
    return float(np.abs(new - old)[inside].max())


def refine(gray, quad, polarity, bands=(10, 4), max_shift=None, prev=None):
    """Refine `quad` to the image edges. Returns (quad, info).

    Sides without enough edge evidence take the previous frame's side moved with the fitted ones
    (_fill_missing). info holds per-side inlier counts and the median absolute line residual (px).
    """
    info = {}
    for band in bands:
        lines, counts, resid = _fit_sides(gray, quad, polarity, band)
        if not any(counts):
            if not info and prev is not None:  # no edge at all: carry the shape, move it with the prediction
                quad = prev + (quad - prev).mean(0)
            break
        new = corners_from_lines(_fill_missing(lines, quad, prev))
        limit = max_shift if max_shift is not None else 1.5 * band
        if new is None or _shift(new, quad, gray.shape) > limit:
            break
        quad = new
        info = {"counts": counts, "resid": float(np.median(resid)) if resid else None}
    return quad, info
