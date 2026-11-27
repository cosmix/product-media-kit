"""Frame I/O: decode a clip with OpenCV, encode through an ffmpeg pipe."""
import subprocess

import cv2
import numpy as np


def read_frames(path):
    """All frames of `path` as BGR uint8 arrays, plus the clip's fps."""
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise SystemExit(f"cannot open {path}")
    fps = cap.get(cv2.CAP_PROP_FPS)
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    cap.release()
    if not frames:
        raise SystemExit(f"no frames in {path}")
    return frames, fps


def grays(frames, blur=1.0):
    """(uint8 grey for KLT, float32 grey blurred by `blur` px for edge profiles) per frame."""
    g = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    b = [cv2.GaussianBlur(x.astype(np.float32), (0, 0), blur) for x in g]
    return g, b


class Writer:
    """H.264 writer fed raw BGR frames; high quality so the proof shows the composite, not the codec."""

    def __init__(self, path, w, h, fps, crf=14):
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
               "-r", f"{fps}", "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
               "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(path)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def write(self, frame):
        self.proc.stdin.write(np.ascontiguousarray(frame).tobytes())

    def close(self):
        self.proc.stdin.close()
        if self.proc.wait() != 0:
            raise SystemExit("ffmpeg failed writing the video")
