"""Everything that talks to ffmpeg: probing, sampling and grabbing frames."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import numpy as np

from .paths import ffmpeg_path


class VideoError(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class VideoInfo:
    duration: float
    width: int
    height: int


def probe(path: str) -> VideoInfo:
    """Read duration and size from ffmpeg's banner (ffprobe is not bundled)."""
    out = subprocess.run(
        [ffmpeg_path(), "-hide_banner", "-nostdin", "-i", path],
        capture_output=True,
    ).stderr.decode("utf-8", "replace")
    size = re.search(r"Stream #.*?Video:.*?[ ,](\d{2,5})x(\d{2,5})", out)
    if not size:
        raise VideoError("Dosyada görüntü bulunamadı.")
    width, height = int(size[1]), int(size[2])
    if re.search(r"rotation of -?(90|270)", out):
        width, height = height, width
    dur = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not dur:
        raise VideoError("Videonun süresi okunamadı.")
    seconds = int(dur[1]) * 3600 + int(dur[2]) * 60 + float(dur[3])
    return VideoInfo(seconds, width, height)


def fit_size(info: VideoInfo, width: int) -> tuple[int, int]:
    """Size of the frame scaled to `width`, never upscaled, both sides even."""
    width = min(width, info.width)
    height = round(width * info.height / info.width)
    return max(2, width // 2 * 2), max(2, height // 2 * 2)


def iter_samples(
    path: str,
    step: float,
    size: tuple[int, int],
    cancelled: Callable[[], bool] = lambda: False,
) -> Iterator[np.ndarray]:
    """Yield one grayscale frame every `step` seconds; frame n is at n * step."""
    width, height = size
    cmd = [
        ffmpeg_path(), "-v", "error", "-nostdin", "-i", path, "-an", "-sn", "-dn",
        "-vf", f"fps={1 / step:.6f}:start_time=0:round=up,scale={width}:{height}:flags=area,format=gray",
        "-f", "rawvideo", "-",
    ]  # fmt: skip
    nbytes = width * height
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=nbytes)
    try:
        while True:
            if cancelled():
                raise Cancelled
            buf = proc.stdout.read(nbytes)
            if len(buf) < nbytes:
                break
            yield np.frombuffer(buf, np.uint8).reshape(height, width)
    finally:
        proc.kill()
        proc.stdout.close()
        proc.wait()


def grab_frame(path: str, t: float, info: VideoInfo) -> np.ndarray | None:
    """Decode the full-resolution BGR frame shown at time `t`."""
    t -= 0.02  # ffmpeg returns the first frame at or after the time; samples hold the one before
    out = subprocess.run(
        [
            ffmpeg_path(), "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", path,
            "-an", "-sn", "-dn", "-frames:v", "1", "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
        ],
        capture_output=True,
    ).stdout  # fmt: skip
    if len(out) != info.width * info.height * 3:
        return None
    return np.frombuffer(out, np.uint8).reshape(info.height, info.width, 3)
