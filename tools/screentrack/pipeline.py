"""One clip end to end: track, derive the display quad, measure, write the JSON and the check sheet."""
import json

import numpy as np

from . import bezel, check, config, track
from .geometry import clip_aspect, frame_overlap, inset_quad
from .video import grays, read_frames

CAPTURE_ASPECTS = {"16:10": 16 / 10, "16:9": 16 / 9}


def track_clip(name, cfg):
    """Track clip `name` with its settings `cfg` (config.load_clips); returns a dict with frames, fps,
    ref and screen quads per frame, inset and the settings."""
    frames, fps = read_frames(config.SRC / f"{name}.mp4")
    if cfg["seed_frame"] >= len(frames):
        raise SystemExit(f"{name}: seed_frame {cfg['seed_frame']} is past the clip's {len(frames)} frames")
    g, b = grays(frames)
    raw = track.run(g, b, cfg["seed_frame"], np.array(cfg["seed"], np.float64), cfg["polarity"])
    refs = track.smooth(raw)
    inset = cfg["inset"]
    if inset is None:
        s = cfg["seed_frame"]
        inset = bezel.measure_inset(b[s], refs[s])
    screens = {f: inset_quad(q, inset) for f, q in refs.items()}
    h, w = frames[0].shape[:2]
    screens = {f: q for f, q in screens.items() if frame_overlap(q, w, h) > 0}
    refs = {f: refs[f] for f in screens}
    return {"name": name, "frames": frames, "blurred": b, "fps": fps, "raw": raw, "refs": refs,
            "screens": screens, "inset": inset, "cfg": cfg}


def measure(t):
    """Accuracy and aspect numbers for a tracked clip."""
    h, w = t["frames"][0].shape[:2]
    raw = {f: inset_quad(t["raw"][f][0], t["inset"]) for f in t["screens"]}
    jit, jit_at = check.jitter(t["screens"], w, h)
    jit_raw, _ = check.jitter(raw, w, h)
    lk_max, lk_p95, lk_at, _ = check.lock(t["blurred"], t["refs"], t["cfg"]["polarity"])
    full = [f for f, q in t["screens"].items() if frame_overlap(q, w, h) > 0.999]
    ratio, focal, ratios = None, None, []
    if full:
        ratio, focal, ratios = clip_aspect([t["screens"][f] for f in full], w, h, t["cfg"].get("focal"))
    fit = min(CAPTURE_ASPECTS, key=lambda k: abs(CAPTURE_ASPECTS[k] - ratio)) if ratio else None
    sources = [t["raw"][f][1].get("source") for f in t["screens"]]
    edged = sum(1 for f in t["screens"] if t["raw"][f][1].get("counts"))
    return {"jitter_px": round(jit, 3), "jitter_frame": jit_at, "jitter_unsmoothed_px": round(jit_raw, 3),
            "edge_offset_max_px": lk_max and round(lk_max, 3), "edge_offset_p95_px": lk_p95 and round(lk_p95, 3),
            "edge_offset_worst_frame": lk_at, "aspect_ratio": ratio and round(ratio, 4),
            "aspect_ratio_iqr": [round(float(x), 4) for x in np.percentile(ratios, [25, 75])] if len(ratios) else None,
            "aspect_fit": fit, "focal_px": focal and round(focal, 1), "frames_tracked": len(t["screens"]),
            "frames_edge_locked": edged, "frames_klt": sources.count("klt"),
            "frames_klt_shift": sources.count("klt-shift"), "frames_velocity": sources.count("velocity")}


def write(t, m):
    """broll/track/<clip>.json and <clip>_check.png."""
    config.OUT.mkdir(parents=True, exist_ok=True)
    h, w = t["frames"][0].shape[:2]
    per = []
    for n in range(len(t["frames"])):
        q = t["screens"].get(n)
        vis = q is not None and frame_overlap(q, w, h) > 0
        per.append({"frame": n, "visible": bool(vis),
                    "corners": [[round(float(x), 3), round(float(y), 3)] for x, y in q] if vis else None})
    doc = {"clip": f"broll/gen/omni/{t['name']}.mp4", "fps": t["fps"], "width": w, "height": h,
           "corner_order": "TL,TR,BR,BL", "screen_inset_of_tracked_edge": [round(x, 5) for x in t["inset"]],
           "tracked_edge": t["cfg"]["reference"], "matte": None, "metrics": m, "frames": per}
    (config.OUT / f"{t['name']}.json").write_text(json.dumps(doc, indent=1) + "\n")
    check.sheet(t["frames"], t["screens"], t["refs"], config.OUT / f"{t['name']}_check.png", t["name"])
