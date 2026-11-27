"""Quad and homography helpers. A quad is a (4, 2) float array ordered TL, TR, BR, BL in pixels."""
import cv2
import numpy as np

UNIT = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float64)


def homography(src, dst):
    """3x3 homography mapping the 4 points `src` onto `dst`."""
    return cv2.getPerspectiveTransform(np.float32(src), np.float32(dst)).astype(np.float64)


def apply(h, pts):
    """Points (n, 2) mapped through homography `h`."""
    p = np.c_[np.asarray(pts, np.float64), np.ones(len(pts))] @ h.T
    return p[:, :2] / p[:, 2:3]


def inset_quad(ref, inset):
    """The quad at fractional insets (left, top, right, bottom) inside `ref`, in ref's own projective frame."""
    l, t, r, b = inset
    inner = np.array([[l, t], [1 - r, t], [1 - r, 1 - b], [l, 1 - b]], np.float64)
    return apply(homography(UNIT, ref), inner)


def sides(quad):
    """The four sides as (start, end) pairs: top, right, bottom, left, each running clockwise."""
    return [(quad[i], quad[(i + 1) % 4]) for i in range(4)]


def intersect(l1, l2):
    """Intersection of two lines given as (point, unit direction)."""
    (p, d), (q, e) = l1, l2
    a = np.array([[d[0], -e[0]], [d[1], -e[1]]])
    if abs(np.linalg.det(a)) < 1e-9:
        return None
    s = np.linalg.solve(a, q - p)[0]
    return p + s * d


def corners_from_lines(lines):
    """Quad corners from side lines top, right, bottom, left: TL = left x top, TR = top x right, ..."""
    out = [intersect(lines[3], lines[0]), intersect(lines[0], lines[1]),
           intersect(lines[1], lines[2]), intersect(lines[2], lines[3])]
    return None if any(c is None for c in out) else np.array(out)


def frame_overlap(quad, w, h):
    """Fraction of the quad's area that lies inside the w x h frame."""
    area = abs(cv2.contourArea(np.float32(quad)))
    if area < 1:
        return 0.0
    frame = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    inter, _ = cv2.intersectConvexConvex(np.float32(quad), frame)
    return float(inter) / area


def _edge_vectors(quad):
    """Zhang and He, "Whiteboard scanning and image enhancement" (2007): the homogeneous images n2, n3
    of the rectangle's width and height directions (paper order m1 TL, m2 TR, m3 BL, m4 BR)."""
    m1, m2, m4, m3 = (np.r_[c, 1.0] for c in quad)
    k2 = np.cross(m1, m4) @ m3 / (np.cross(m2, m4) @ m3)
    k3 = np.cross(m1, m4) @ m2 / (np.cross(m3, m4) @ m2)
    return k2 * m2 - m1, k3 * m3 - m1


def aspect_ratio(quad, w, h, focal):
    """Physical width/height of the rectangle imaged as `quad` by a camera of focal length `focal` px
    with its principal point at the frame centre."""
    n2, n3 = _edge_vectors(quad)
    a_inv = np.linalg.inv(np.array([[focal, 0, w / 2], [0, focal, h / 2], [0, 0, 1]]))
    q = a_inv.T @ a_inv
    return float(np.sqrt((n2 @ q @ n2) / (n3 @ q @ n3)))


def clip_aspect(quads, w, h, focal=None):
    """(aspect, focal, per-frame aspects) for one rigid rectangle seen in many frames.

    With `focal` given it is used as is (for a clip whose views are too alike to solve it).

    A single view with one vanishing point at infinity (vertical sides staying vertical, as in these
    lateral moves) does not fix the focal length, so it is chosen as the one under which the
    per-frame aspects agree best (least spread of log aspect); the clip's views differ in angle, which
    is what makes that minimum well defined.
    """
    focals = [focal] if focal else np.geomspace(0.4 * w, 12 * w, 160)
    best = None
    for f in focals:
        r = np.array([aspect_ratio(q, w, h, f) for q in quads])
        spread = float(np.std(np.log(r)))
        if best is None or spread < best[0]:
            best = (spread, f, r)
    _, f, r = best
    return float(np.median(r)), float(f), r
