"""Proof composite: the test card warped onto the tracked display of every frame, matched to the plate."""
import cv2
import numpy as np

from . import look
from .edges import side_spreads
from .geometry import homography, sides
from .video import Writer

REFLECTION_CAP = 0.08   # caps the plate's light reused as the glass reflection (keeps plate artefacts faint)
# Spread calibration on synthetic steps (Gaussian blur sigma, box length L, then the 1 px analysis
# blur): spread^2 = SPREAD_BASE + SPREAD_GAUSS * sigma^2 + SPREAD_BOX * L^2 / 12, within 2 % for
# sigma 0.5..4 px and L 5..20 px. The main-lobe cut-off in edges._spread is why the factors are < 1.
SPREAD_BASE, SPREAD_GAUSS, SPREAD_BOX = 1.10, 0.739, 0.93


def _windowed_median(values, frames, half=6):
    """Centred running median of per-frame arrays over the frames present in `frames`."""
    idx = np.array(frames)
    arr = np.array([values[f] for f in frames])
    return {f: np.median(arr[np.abs(idx - f) <= half], axis=0) for f in frames}


def _blur_fit(spreads, quad, v):
    """(total sigma^2, motion length^2) from per-side edge spreads: a side whose normal makes angle
    theta with the motion sees sigma^2 + (L cos theta)^2 / 12 (a box of length L has variance L^2/12)."""
    speed = float(np.hypot(*v))
    rows, rhs = [], []
    for s, (a, b) in zip(spreads, sides(quad)):
        if s is None:
            continue
        d = (b - a) / np.linalg.norm(b - a)
        c = (d[1] * v[0] - d[0] * v[1]) / speed if speed > 1e-6 else 0.0
        rows.append([1.0, c * c / 12])
        rhs.append(s * s)
    if not rows:
        return None
    a = np.array(rows)
    if np.ptp(a[:, 1]) < 0.01:
        return float(np.mean(rhs)), 0.0
    sol = np.linalg.lstsq(a, np.array(rhs), rcond=None)[0]
    return float(sol[0]), float(max(sol[1], 0.0))


def blur_model(t, frames):
    """Per-frame defocus sigma (px) and the clip's shutter fraction, both measured on the plate's
    tracked edges, converted through the synthetic calibration above."""
    sig, shut = {}, []
    for f in frames:
        sp = side_spreads(t["blurred"][f], t["refs"][f], t["cfg"]["polarity"])
        v = _velocity(t["screens"], f)
        fit = _blur_fit(sp, t["refs"][f], v)
        if fit is None:
            continue
        sig[f] = np.array(np.sqrt(max((fit[0] - SPREAD_BASE) / SPREAD_GAUSS, 0.04)))
        if np.hypot(*v) > 4:
            shut.append(np.sqrt(fit[1] / SPREAD_BOX) / np.hypot(*v))
    fill = float(np.median(list(sig.values()))) if sig else 0.5
    sig = _windowed_median({f: sig.get(f, np.array(fill)) for f in frames}, frames)
    shutter = float(np.clip(np.median(shut), 0, 1)) if shut else 0.0
    return {f: float(s) for f, s in sig.items()}, shutter


def _velocity(screens, f):
    """Display centre velocity (px/frame) by central difference over the frames that exist."""
    a, b = screens.get(f - 1, screens[f]), screens.get(f + 1, screens[f])
    steps = (f - 1 in screens) + (f + 1 in screens)
    return (b.mean(0) - a.mean(0)) / max(steps, 1)


def _card_at(card, quad):
    """The image pre-filtered (area-averaged) to about the display's size on screen, so the warp
    does not alias fine detail (grid lines, text)."""
    ch, cw = card.shape[:2]
    side = max(np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[2] - quad[1]) * cw / ch)
    s = min(1.0, 1.25 * side / cw)
    w, h = max(round(cw * s), 32), max(round(ch * s), 18)
    return cv2.resize(card, (w, h), interpolation=cv2.INTER_AREA), w, h


def compose(frame, quad, card, stats, blur, refl_k, grain, rng):
    """One frame: graded card warped into `quad`, defocused and motion-blurred like the plate, with
    the plate's own glass reflection and matching grain; antialiased by the warped coverage."""
    sigma, v, shutter = blur
    fh, fw = frame.shape[:2]
    m = int(3 * sigma + abs(v).max() + 6)
    lo_xy = np.floor(np.clip(quad.min(0) - m, 0, [fw, fh])).astype(int)
    hi_xy = np.ceil(np.clip(quad.max(0) + m, 0, [fw, fh])).astype(int)
    (x0, y0), (x1, y1) = lo_xy, hi_xy
    if x1 - x0 < 2 or y1 - y0 < 2:
        return frame
    small, w, h = _card_at(card, quad)
    alpha = look.card_alpha(w, h, radius=0.02 * h)
    rgb = look.grade(small.astype(np.float32) / 255, stats) * look.falloff(w, h)
    rgba = np.dstack([rgb * alpha[..., None], alpha]).astype(np.float32)
    src = np.array([[-0.5, -0.5], [w - 0.5, -0.5], [w - 0.5, h - 0.5], [-0.5, h - 0.5]])
    hom = homography(src, quad - [x0, y0])
    warped = cv2.warpPerspective(rgba, hom, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR,
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    if sigma > 0.3:
        warped = cv2.GaussianBlur(warped, (0, 0), sigma)
    kern = look.motion_kernel(v, shutter)
    if kern is not None:
        warped = cv2.filter2D(warped, -1, kern, borderType=cv2.BORDER_CONSTANT)
    a = warped[..., 3:4]
    plate = frame[y0:y1, x0:x1].astype(np.float32) / 255
    refl = np.clip(plate - stats[3], 0, REFLECTION_CAP) * refl_k
    noise = rng.standard_normal(a.shape[:2]).astype(np.float32)[..., None] * grain
    out = plate * (1 - a) + warped[..., :3] + (refl + noise) * a
    res = frame.copy()
    res[y0:y1, x0:x1] = np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8)
    return res


def render(t, path, image=None, crf=14):
    """Write the composite of tracked clip `t` to `path`: `image` (BGR array, shown unsqueezed only
    when it has the display's aspect) on the screen, or the test card when None."""
    frames, screens = t["frames"], t["screens"]
    vis = sorted(screens)
    card = look.test_card(t["name"]) if image is None else image
    stats = _windowed_median({f: look.plate_stats(frames[f], screens[f]) for f in vis}, vis) if vis else {}
    sigmas, shutter = blur_model(t, vis) if vis else ({}, 0.0)
    grain = float(np.median([look.noise_sigma(frames[f], screens[f]) for f in vis[::6]])) if vis else 0.0
    rng = np.random.default_rng(7)
    h, w = frames[0].shape[:2]
    out = Writer(path, w, h, t["fps"], crf)
    try:
        for n, frame in enumerate(frames):
            if n in screens:
                blur = (sigmas[n], _velocity(screens, n), shutter)
                frame = compose(frame, screens[n], card, stats[n], blur, t["cfg"]["reflection"], grain, rng)
            out.write(frame)
    finally:
        out.close()
    return {"defocus_sigma_px": round(float(np.median(list(sigmas.values()))), 2) if sigmas else None,
            "shutter": round(shutter, 3), "grain_sigma": round(grain, 4)}
