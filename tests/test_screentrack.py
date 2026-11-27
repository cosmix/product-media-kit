"""tools/screentrack.py: aspect recovery, tracking a synthetic clip against ground truth, clips.json validation."""

import importlib
import importlib.util
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

KIT = Path(__file__).resolve().parents[1]
CLIP = "04_desk_device"
W, H, FRAMES, SEED_FRAME = 640, 360, 30, 12
SCREEN = (150, 80, 469, 279)  # canvas pixels x0, y0, x1, y1 of the lit screen: 320 x 200, 16:10
STEP = 1.7  # px the camera pans per frame
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


@pytest.fixture(scope="module")
def st():
    """The screentrack package (and the CLI script) loaded the way `uv run tools/screentrack.py` sees them."""
    with pytest.MonkeyPatch.context() as mp:
        mp.syspath_prepend(str(KIT / "tools"))
        pkg = {n: importlib.import_module(f"screentrack.{n}") for n in ("config", "geometry", "pipeline", "video")}
        spec = importlib.util.spec_from_file_location("screentrack_cli", KIT / "tools" / "screentrack.py")
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        yield SimpleNamespace(cli=cli, **pkg)


def project(st, mp, tmp_path):
    """A tmp project root with broll/gen/omni/ and the engine pointed at it."""
    root = tmp_path / "project"
    (root / "broll" / "gen" / "omni").mkdir(parents=True, exist_ok=True)
    mp.setattr(st.config, "ROOT", root)
    mp.setattr(st.config, "SRC", root / "broll" / "gen" / "omni")
    mp.setattr(st.config, "OUT", root / "broll" / "track")
    return root


# geometry: a known rectangle seen through a pinhole camera


def projected(aspect, focal, yaw, pitch, shift, w=1920, h=1080):
    """Corners TL, TR, BR, BL of an aspect x 1 rectangle turned by yaw and pitch, seen at `shift`."""
    pts = np.array([[-aspect, -1, 0], [aspect, -1, 0], [aspect, 1, 0], [-aspect, 1, 0]], float) / 2
    cy, sy, cp, sp = np.cos(yaw), np.sin(yaw), np.cos(pitch), np.sin(pitch)
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rp = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    cam = pts @ (ry @ rp).T + np.array([shift[0], shift[1], 2.5])
    return np.c_[focal * cam[:, 0] / cam[:, 2] + w / 2, focal * cam[:, 1] / cam[:, 2] + h / 2]


VIEWS = [(0.5, 0.1, (0.1, 0.0)), (0.3, -0.15, (-0.2, 0.1)), (-0.4, 0.2, (0.0, -0.1)),
         (-0.6, -0.1, (0.2, 0.0)), (0.1, 0.35, (-0.1, 0.1))]


def test_aspect_ratio_recovers_16_by_10(st):
    for yaw, pitch, shift in VIEWS:
        quad = projected(1.6, 1500.0, yaw, pitch, shift)
        assert st.geometry.aspect_ratio(quad, 1920, 1080, 1500.0) == pytest.approx(1.6, abs=1e-6)


def test_clip_aspect_solves_focal_from_varied_views(st):
    quads = [projected(1.6, 1500.0, *v) for v in VIEWS]
    ratio, focal, per_frame = st.geometry.clip_aspect(quads, 1920, 1080)
    assert ratio == pytest.approx(1.6, rel=0.02)
    assert focal == pytest.approx(1500.0, rel=0.1)
    assert len(per_frame) == len(VIEWS)


def test_clip_aspect_uses_a_given_focal(st):
    quads = [projected(1.6, 1500.0, *v) for v in VIEWS[:2]]
    ratio, focal, _ = st.geometry.clip_aspect(quads, 1920, 1080, 1500.0)
    assert focal == 1500.0
    assert ratio == pytest.approx(1.6, abs=1e-6)


# tracking: a lit screen panning across a textured scene


def truth(frame):
    """Edge corners TL, TR, BR, BL of the lit screen in `frame` (pixel centres are integers)."""
    x0, y0, x1, y1 = SCREEN
    dx = STEP * frame
    return np.array([[x0 - 0.5 - dx, y0 - 0.5], [x1 + 0.5 - dx, y0 - 0.5],
                     [x1 + 0.5 - dx, y1 + 0.5], [x0 - 0.5 - dx, y1 + 0.5]])


def scene():
    """A wide canvas: noise texture, a lit screen with its own texture, a little blur."""
    rng = np.random.default_rng(3)
    base = rng.random((H, W + 100)).astype(np.float32)
    canvas = cv2.GaussianBlur(base, (0, 0), 2.0)
    canvas = 50 + 400 * (canvas - canvas.mean())
    x0, y0, x1, y1 = SCREEN
    inner = cv2.GaussianBlur(rng.random((y1 - y0 + 1, x1 - x0 + 1)).astype(np.float32), (0, 0), 3.0)
    canvas[y0:y1 + 1, x0:x1 + 1] = 215 + 150 * (inner - inner.mean())
    return np.clip(cv2.GaussianBlur(canvas, (0, 0), 0.8), 0, 255)


def write_clip(st, path):
    canvas = scene()
    out = st.video.Writer(path, W, H, 30, crf=0)
    for i in range(FRAMES):
        m = np.float32([[1, 0, -STEP * i], [0, 1, 0]])
        grey = cv2.warpAffine(canvas, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out.write(cv2.cvtColor(np.round(grey).astype(np.uint8), cv2.COLOR_GRAY2BGR))
    out.close()


def clip_settings(**over):
    cfg = {"seed_frame": SEED_FRAME, "seed": (truth(SEED_FRAME) + [[1.5, -1.0], [-1.2, 1.4], [1.0, 1.0], [-1.5, -1.5]]).tolist(),
           "reference": "screen", "polarity": -1, "inset": [0, 0, 0, 0], "reflection": 0.3}
    return cfg | over


def write_clips_file(root, **over):
    out = root / "broll" / "track"
    out.mkdir(parents=True, exist_ok=True)
    (out / "clips.json").write_text(json.dumps({CLIP: clip_settings(**over)}))


@needs_ffmpeg
def test_synthetic_clip_tracks_within_a_pixel(st, tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        root = project(st, mp, tmp_path)
        write_clip(st, st.config.SRC / f"{CLIP}.mp4")
        write_clips_file(root)
        t = st.pipeline.track_clip(CLIP, st.config.load_clips()[CLIP])
        assert sorted(t["screens"]) == list(range(FRAMES))
        errors = [np.linalg.norm(t["screens"][f] - truth(f), axis=1).max() for f in range(FRAMES)]
        assert max(errors) < 1.0, f"worst corner error {max(errors):.2f} px at frame {int(np.argmax(errors))}"
        metrics = st.pipeline.measure(t)
        assert metrics["aspect_fit"] == "16:10" and metrics["aspect_ratio"] == pytest.approx(1.6, rel=0.02)
        assert metrics["jitter_px"] < 0.5


@needs_ffmpeg
def test_cli_writes_track_check_sheet_and_candidate(st, tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        root = project(st, mp, tmp_path)
        write_clip(st, st.config.SRC / f"{CLIP}.mp4")
        write_clips_file(root)
        png = tmp_path / "screen.png"
        cv2.imwrite(str(png), np.full((100, 160, 3), 200, np.uint8))
        st.cli.main(["--image", f"{CLIP}={png}"])
        doc = json.loads((root / "broll" / "track" / f"{CLIP}.json").read_text())
        assert doc["corner_order"] == "TL,TR,BR,BL" and len(doc["frames"]) == FRAMES
        assert (root / "broll" / "track" / f"{CLIP}_check.png").is_file()
        assert (root / "broll" / "candidates" / f"{CLIP}.mp4").stat().st_size > 0
        assert not (root / "broll" / "track" / f"{CLIP}_proof.mp4").exists()


def test_seed_frame_past_the_clip_is_refused(st, tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        root = project(st, mp, tmp_path)
        mp.setattr(st.pipeline, "read_frames", lambda _path: ([np.zeros((H, W, 3), np.uint8)] * 3, 30.0))
        write_clips_file(root, seed_frame=3)
        with pytest.raises(SystemExit, match=r"seed_frame 3 is past the clip's 3 frames"):
            st.pipeline.track_clip(CLIP, st.config.load_clips()[CLIP])


# clips.json validation


def load_with(st, tmp_path, text):
    with pytest.MonkeyPatch.context() as mp:
        root = project(st, mp, tmp_path)
        if text is not None:
            (root / "broll" / "track").mkdir(parents=True, exist_ok=True)
            (root / "broll" / "track" / "clips.json").write_text(text)
        return st.config.load_clips()


def test_missing_clips_file_says_what_to_create(st, tmp_path):
    with pytest.raises(SystemExit) as err:
        load_with(st, tmp_path, None)
    assert "clips.json not found" in str(err.value)
    assert 'guides/video.md "Screen tracking"' in str(err.value)


def test_valid_clips_file_loads_with_numbers_normalised(st, tmp_path):
    clips = load_with(st, tmp_path, json.dumps({CLIP: clip_settings(focal=1500, inset=None)}))
    cfg = clips[CLIP]
    assert cfg["focal"] == 1500.0 and cfg["inset"] is None and cfg["polarity"] == -1
    assert all(isinstance(v, float) for corner in cfg["seed"] for v in corner)


@pytest.mark.parametrize(("over", "field"), [
    ({"polarity": 0}, "polarity"),
    ({"reference": "bezel"}, "reference"),
    ({"seed": [[0, 0], [1, 0], [1, 1]]}, "seed"),
    ({"seed": [[0, 0], [1, 0], [1, 1], [0, "x"]]}, "seed"),
    ({"seed_frame": 1.5}, "seed_frame"),
    ({"seed_frame": -1}, "seed_frame"),
    ({"inset": [0.1, 0.1, 0.7, 0.1]}, "inset"),
    ({"focal": 0}, "focal"),
    ({"reflection": "high"}, "reflection"),
])
def test_bad_field_names_the_clip_and_the_field(st, tmp_path, over, field):
    with pytest.raises(SystemExit) as err:
        load_with(st, tmp_path, json.dumps({CLIP: clip_settings(**over)}))
    assert f"clip '{CLIP}', field '{field}'" in str(err.value)


def test_unknown_and_missing_fields_are_named(st, tmp_path):
    with pytest.raises(SystemExit, match=rf"clip '{CLIP}' has unknown field\(s\) \['colour'\]"):
        load_with(st, tmp_path, json.dumps({CLIP: clip_settings(colour="red")}))
    cfg = clip_settings()
    del cfg["seed"]
    with pytest.raises(SystemExit, match=rf"clip '{CLIP}' lacks field\(s\) \['seed'\]"):
        load_with(st, tmp_path, json.dumps({CLIP: cfg}))


@pytest.mark.parametrize("text", ["{", "[]", "{}"])
def test_unusable_clips_file_is_refused(st, tmp_path, text):
    with pytest.raises(SystemExit, match="clips.json"):
        load_with(st, tmp_path, text)


def test_cli_refuses_an_unknown_clip(st, tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        root = project(st, mp, tmp_path)
        write_clips_file(root)
        with pytest.raises(SystemExit) as err:
            st.cli.main(["no_such_clip"])
        assert err.value.code == 2
