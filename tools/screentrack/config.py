"""Per-clip tracking setup, read from the project file broll/track/clips.json.

The file maps a clip name (the stem of broll/gen/omni/<clip>.mp4) to a hand-placed seed quad on one
good frame and what that quad follows:

    {"<clip>": {"seed_frame": 0, "seed": [[x, y], [x, y], [x, y], [x, y]], "reference": "screen",
                "polarity": 1, "inset": null, "focal": 1500.0, "reflection": 0.3}}

`seed_frame` is a frame where the display is fully visible; `seed` is its four corners in pixels,
TL, TR, BR, BL.
`reference` is "screen" when the tracked edge is the display's own border (a lit screen against a black
bezel) and "outer" when it is the device's outer edge against its surroundings (a dark screen whose
border with the bezel is too faint to track); the display quad is then the measured bezel inset of the
outer quad.
`polarity` is 1 when the inside of the tracked edge is darker than the outside, -1 when brighter.
`inset` (left, top, right, bottom fractions) overrides the measured bezel when set, null measures it.
`focal` (px, optional) fixes the focal length for the aspect measurement; without it the clip solves it
(geometry.clip_aspect), which needs views from clearly different angles. A clip that sees the display
from nearly one angle needs it: reuse the value solved on another clip from the same generator and
framing, and revisit it when a clip with a different lens or framing is added.
`reflection` scales the plate's own screen light reused as the glass reflection in the proof.
"""
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "broll" / "gen" / "omni"
OUT = ROOT / "broll" / "track"

REQUIRED = ("seed_frame", "seed", "reference", "polarity", "inset", "reflection")
KEYS = REQUIRED + ("focal",)
REFERENCES = ("screen", "outer")
GUIDE = 'guides/video.md "Screen tracking"'


def clips_file():
    """Where the project keeps the clip settings (resolved at call time so tests can move OUT)."""
    return OUT / "clips.json"


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _bad(name, field, want, got):
    raise SystemExit(f"{clips_file()}: clip {name!r}, field {field!r}: {want}, got {got!r}")


def _check_seed(name, seed):
    ok = isinstance(seed, list) and len(seed) == 4 and all(
        isinstance(p, list) and len(p) == 2 and all(_num(v) for v in p) for p in seed)
    if not ok:
        _bad(name, "seed", "want four [x, y] corners TL, TR, BR, BL in pixels", seed)
    return [[float(x), float(y)] for x, y in seed]


def _check_inset(name, inset):
    if inset is None:
        return None
    if not (isinstance(inset, list) and len(inset) == 4 and all(_num(v) and 0 <= v < 0.5 for v in inset)):
        _bad(name, "inset", "want null or [left, top, right, bottom] fractions from 0 to below 0.5", inset)
    return [float(v) for v in inset]


def _check_clip(name, raw):
    """One validated clip entry with every number as int/float; SystemExit naming clip and field."""
    if not isinstance(raw, dict):
        raise SystemExit(f"{clips_file()}: clip {name!r} must be an object, got {raw!r}")
    unknown = sorted(set(raw) - set(KEYS))
    if unknown:
        raise SystemExit(f"{clips_file()}: clip {name!r} has unknown field(s) {unknown}; known: {list(KEYS)}")
    missing = [k for k in REQUIRED if k not in raw]
    if missing:
        raise SystemExit(f"{clips_file()}: clip {name!r} lacks field(s) {missing}")
    frame = raw["seed_frame"]
    if not (isinstance(frame, int) and not isinstance(frame, bool) and frame >= 0):
        _bad(name, "seed_frame", "want an integer frame number from 0", frame)
    if raw["reference"] not in REFERENCES:
        _bad(name, "reference", f"want one of {list(REFERENCES)}", raw["reference"])
    if isinstance(raw["polarity"], bool) or raw["polarity"] not in (1, -1):
        _bad(name, "polarity", "want 1 (inside darker) or -1 (inside brighter)", raw["polarity"])
    if not (_num(raw["reflection"]) and raw["reflection"] >= 0):
        _bad(name, "reflection", "want a number from 0", raw["reflection"])
    cfg = {"seed_frame": frame, "seed": _check_seed(name, raw["seed"]), "reference": raw["reference"],
           "polarity": int(raw["polarity"]), "inset": _check_inset(name, raw["inset"]),
           "reflection": float(raw["reflection"])}
    if "focal" in raw:
        if not (_num(raw["focal"]) and raw["focal"] > 0):
            _bad(name, "focal", "want a focal length in px above 0", raw["focal"])
        cfg["focal"] = float(raw["focal"])
    return cfg


def load_clips():
    """{clip: settings} from broll/track/clips.json; SystemExit with what to fix when it is wrong."""
    path = clips_file()
    if not path.is_file():
        raise SystemExit(f"{path} not found: create it with one entry per clip to track "
                         f"(fields and how to place the seed in {GUIDE}).")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{path}: cannot read it as JSON: {exc}") from exc
    if not isinstance(data, dict) or not data:
        raise SystemExit(f"{path}: want an object with one entry per clip name ({GUIDE}).")
    return {name: _check_clip(name, raw) for name, raw in data.items()}
