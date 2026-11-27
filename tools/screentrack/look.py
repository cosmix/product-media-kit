"""Plate matching for the proof composite: the test card, per-frame grade measurements taken from the
plate, and the filters that make an inserted screen sit in it (defocus, motion blur, grade, grain)."""
import cv2
import numpy as np

CW, CH = 1920, 1080
GLOW = 1.9             # display white relative to the mean of the surroundings just around the device
CORNER_COLOURS = [(60, 60, 255), (60, 220, 60), (255, 120, 40), (40, 220, 255)]  # BGR: TL red, TR green, BR blue, BL yellow


def test_card(label):
    """High-contrast 1920x1080 card: grid, edge border, corner brackets, circles, colour bars, text."""
    c = np.full((CH, CW, 3), 38, np.uint8)
    for x in range(0, CW + 1, 120):
        cv2.line(c, (x, 0), (x, CH), (150, 150, 150), 2)
    for y in range(0, CH + 1, 120):
        cv2.line(c, (0, y), (CW, y), (150, 150, 150), 2)
    cv2.rectangle(c, (0, 0), (CW - 1, CH - 1), (255, 255, 255), 8)
    cv2.line(c, (CW // 2, 0), (CW // 2, CH), (255, 255, 255), 4)
    cv2.line(c, (0, CH // 2), (CW, CH // 2), (255, 255, 255), 4)
    cv2.circle(c, (CW // 2, CH // 2), 420, (255, 255, 255), 6, cv2.LINE_AA)
    cv2.circle(c, (CW // 2, CH // 2), 200, (255, 255, 255), 6, cv2.LINE_AA)
    for (x, y), col in zip([(0, 0), (CW, 0), (CW, CH), (0, CH)], CORNER_COLOURS):
        sx, sy = (1 if x == 0 else -1), (1 if y == 0 else -1)
        cv2.rectangle(c, (x, y), (x + sx * 260, y + sy * 60), col, -1)
        cv2.rectangle(c, (x, y), (x + sx * 60, y + sy * 260), col, -1)
    bars = [(255, 255, 255), (0, 255, 255), (255, 255, 0), (0, 255, 0), (255, 0, 255), (0, 0, 255), (255, 0, 0)]
    for i, col in enumerate(bars):
        cv2.rectangle(c, (420 + i * 154, 800), (420 + (i + 1) * 154, 900), col, -1)
    cv2.putText(c, "SCREEN TRACK PROOF", (470, 300), cv2.FONT_HERSHEY_DUPLEX, 3.0, (255, 255, 255), 6, cv2.LINE_AA)
    cv2.putText(c, label, (480, 380), cv2.FONT_HERSHEY_DUPLEX, 1.6, (200, 200, 200), 3, cv2.LINE_AA)
    return c


def card_alpha(w, h, radius):
    """Antialiased rounded-rectangle coverage (display corners) at w x h, radius in px."""
    s = 4
    m = np.zeros((h * s, w * s), np.uint8)
    r = int(radius * s)
    cv2.rectangle(m, (r, 0), (w * s - 1 - r, h * s - 1), 255, -1)
    cv2.rectangle(m, (0, r), (w * s - 1, h * s - 1 - r), 255, -1)
    for cx, cy in [(r, r), (w * s - 1 - r, r), (w * s - 1 - r, h * s - 1 - r), (r, h * s - 1 - r)]:
        cv2.circle(m, (cx, cy), r, 255, -1)
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def plate_stats(frame, quad):
    """Grade measurements around and inside the display quad: surround colour (median BGR of a ring just
    outside the device), and the screen's 5th / 99th percentile grey (black level, brightest)."""
    c = quad.mean(0)
    ring = np.zeros(frame.shape[:2], np.uint8)
    cv2.fillConvexPoly(ring, np.int32(c + (quad - c) * 1.35), 255)
    cv2.fillConvexPoly(ring, np.int32(c + (quad - c) * 1.18), 0)
    inner = np.zeros_like(ring)
    cv2.fillConvexPoly(inner, np.int32(c + (quad - c) * 0.94), 255)
    f = frame.astype(np.float32) / 255
    wall = np.median(f[ring > 0], axis=0) if (ring > 0).sum() > 50 else np.full(3, 0.3, np.float32)
    grey = f.mean(axis=2)[inner > 0]
    lo, hi = (np.percentile(grey, [5, 99]) if grey.size > 50 else (0.02, 0.1))
    return np.r_[wall, lo, hi]


def grade(card_bgr, stats):
    """Card (float 0..1 sRGB) as the plate's camera would record the lit display: linear light,
    tinted towards the scene's white balance, highlights rolled off to a white level a little above
    the lit surroundings (a display at night glows, it does not bloom), blacks lifted to the
    screen's measured black. The plate screen's own brightest value is ignored: generated screens
    carry arbitrary content."""
    wall, lo = stats[:3], stats[3]
    tint = 1 + 0.3 * (wall / max(wall.mean(), 1e-3) - 1)
    white = float(np.clip(GLOW * wall.mean(), 0.3, 0.85))
    lin = np.power(card_bgr, 2.2) * tint
    k = 2.0
    lin = white ** 2.2 * (1 - np.exp(-k * lin)) / (1 - np.exp(-k))
    lin = lin + (lo ** 2.2) * (1 - lin)
    return np.power(np.clip(lin, 0, 1), 1 / 2.2)


def falloff(w, h, amount=0.08):
    """Gentle brightness falloff towards the display corners (viewing angle), 1 at the centre."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r2 = ((x / w - 0.5) ** 2 + (y / h - 0.5) ** 2) / 0.5
    return (1 - amount * r2)[..., None]


def motion_kernel(v, shutter):
    """Normalised directional kernel along velocity v (px/frame) for the shutter-open fraction of the
    motion. Gaussian along the motion with the variance of that box (L^2 / 12): the plate's smear is
    soft-edged, and a hard box doubles thin strokes such as text into ghost edges."""
    length = shutter * float(np.hypot(*v))
    if length < 1.0:
        return None
    sigma = length / np.sqrt(12)
    n = int(np.ceil(3 * sigma)) * 2 + 1
    c = n // 2
    d = np.asarray(v, np.float64) / np.hypot(*v)
    y, x = np.mgrid[0:n, 0:n].astype(np.float64) - c
    along, across = x * d[0] + y * d[1], x * d[1] - y * d[0]
    k = np.exp(-0.5 * (along / sigma) ** 2) * np.clip(1 - np.abs(across), 0, None)
    return (k / k.sum()).astype(np.float32)


def noise_sigma(frame, quad):
    """Plate grain: robust std (0..1 units) of the high-pass grey in the ring around the device."""
    c = quad.mean(0)
    ring = np.zeros(frame.shape[:2], np.uint8)
    cv2.fillConvexPoly(ring, np.int32(c + (quad - c) * 1.35), 255)
    cv2.fillConvexPoly(ring, np.int32(c + (quad - c) * 1.18), 0)
    g = frame.mean(axis=2).astype(np.float32) / 255
    hp = g - cv2.GaussianBlur(g, (0, 0), 1.5)
    v = hp[ring > 0]
    return float(1.4826 * np.median(np.abs(v - np.median(v)))) if v.size > 50 else 0.004
