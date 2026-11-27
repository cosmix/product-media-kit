# /// script
# requires-python = ">=3.11"
# dependencies = ["opencv-python-headless>=4.9", "numpy>=1.26"]
# ///
"""Track a device's screen in b-roll clips and prove the track with a test-card composite.

    uv run tools/screentrack.py                       # every clip in broll/track/clips.json
    uv run tools/screentrack.py <clip>                # one clip
    uv run tools/screentrack.py --no-proof            # track, JSON and check sheet only
    uv run tools/screentrack.py --image <clip>=captures/web/<scenario>/<label>.png
        # composite a real screen image instead: broll/candidates/<clip>.mp4, H.264 crf 10

<clip> is the stem of broll/gen/omni/<clip>.mp4. Its seed quad and settings are the project's own
file broll/track/clips.json (guides/video.md "Screen tracking").

Writes broll/track/<clip>.json (per-frame display corners TL,TR,BR,BL), <clip>_check.png and
<clip>_proof.mp4 (or, with --image, broll/candidates/<clip>.mp4). An --image is placed as is, so it
should already have the display's measured aspect (metrics.aspect_ratio in the JSON). The package
tools/screentrack/ holds the stages.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent))

from metrics import timed
from screentrack import config, pipeline, proof


def parse_images(ap, specs, clips):
    """{clip: BGR image} from --image <clip>=<png> arguments."""
    images = {}
    for spec in specs:
        clip, sep, png = spec.partition("=")
        if not sep or clip not in clips:
            ap.error(f"--image wants <clip>=<png> with a clip from {list(clips)}, got {spec!r}")
        img = cv2.imread(png, cv2.IMREAD_COLOR)
        if img is None:
            ap.error(f"cannot read image {png}")
        images[clip] = img
    return images


def aspect_note(name, img, m):
    """A warning when the image's aspect differs from the measured display by more than 3 %."""
    ratio = img.shape[1] / img.shape[0]
    if m["aspect_ratio"] and abs(ratio / m["aspect_ratio"] - 1) > 0.03:
        print(f"{name}: image aspect {ratio:.3f} differs from the display's {m['aspect_ratio']:.3f}; "
              "it will be stretched", file=sys.stderr)


def run_clip(name, cfg, image, no_proof):
    """Track one clip, write its JSON and check sheet, then the proof or the --image composite."""
    t = pipeline.track_clip(name, cfg)
    m = pipeline.measure(t)
    pipeline.write(t, m)
    print(name, json.dumps(m))
    if image is not None:
        aspect_note(name, image, m)
        candidates = config.ROOT / "broll" / "candidates"
        candidates.mkdir(parents=True, exist_ok=True)
        out = proof.render(t, candidates / f"{name}.mp4", image=image, crf=10)
        print(name, "composite", json.dumps(out))
    elif not no_proof:
        print(name, "proof", json.dumps(proof.render(t, config.OUT / f"{name}_proof.mp4")))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clips", nargs="*", help="clip names (default: every clip in broll/track/clips.json)")
    ap.add_argument("--no-proof", action="store_true", help="skip the test-card proof composite")
    ap.add_argument("--image", action="append", default=[], metavar="CLIP=PNG",
                    help="composite PNG on CLIP's screen into broll/candidates/CLIP.mp4 (repeatable)")
    args = ap.parse_args(argv)
    clips = config.load_clips()
    images = parse_images(ap, args.image, clips)
    unknown = [c for c in args.clips if c not in clips]
    if unknown:
        ap.error(f"unknown clip(s) {unknown}; known: {list(clips)}")
    for name in args.clips or list(images) or clips:
        with timed("broll", "screentrack", clip=name):
            run_clip(name, clips[name], images.get(name), args.no_proof)


if __name__ == "__main__":
    main()
