"""Finds the slides in a lecture video.

The video is sampled twice a second and goes through four steps:

1. Regions that move all the time (webcam window, embedded clip) are masked, so
   a lecturer who gestures does not look like a new slide.
2. The timeline is cut wherever something changes *and stays changed*. Mouse
   pointers and people passing by come and go, so they do not cut it.
3. Stretches are compared by content. When everything on one stretch is still
   there on the next (bullets appearing one by one) only the fuller one is kept;
   a slide that comes back later is dropped as a repeat.
4. What does not look like a slide (lecturer filling the frame) is kept but
   marked, so that the user can still pick it.
"""

from __future__ import annotations

import functools
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import speaker
from .video import Cancelled, VideoInfo, fit_size, iter_samples

STEP = 0.5  # seconds between samples
MAX_SAMPLES = 16000  # longer videos are sampled more sparsely
SMALL_W = 160  # width of the frames used for change detection
MID_W = 960  # width of the frames used for content comparison
CELL_DIFF = 10  # gray levels a cell must move to count as changed
BLOCK = 4  # cells per side of an activity block
ACTIVE_RATE = 0.25  # share of samples in which a "moving" block changes
ACTIVE_WINDOW = 20.0  # seconds, each side
SCENE_CHANGE = 0.5  # share of the picture that changes when the whole scene does
MIN_CELLS = 6  # changed cells that make a new stretch
LITTLE = 0.004  # share of the picture; less than this does not count as own content
PICKS = 5  # samples combined into a clean picture of a slide


@dataclass(frozen=True)
class Options:
    keep_builds: bool = False  # keep every step of slides that build up
    sensitivity: int = 1  # 0: fewer slides, 1: normal, 2: more slides

    @property
    def keep_ratio(self) -> float:
        """Share of a picture's content that must survive to call it contained."""
        return (0.88, 0.94, 0.98)[self.sensitivity]


@dataclass
class Slide:
    start: float
    end: float
    picks: list[float]  # times whose median gives a clean picture
    is_slide: bool = True
    speakers: list[speaker.Box] = field(default_factory=list)  # windows that show the lecturer


@dataclass
class _Stretch:
    first: int
    last: int  # inclusive
    picks: list[int]
    mask: np.ndarray  # True where the picture must be ignored, mid resolution
    image: np.ndarray  # mid resolution, gray
    backdrop: np.ndarray | None = None  # what most slides share: template, texture, logo
    is_slide: bool = True
    edges: np.ndarray = field(init=False)
    own: np.ndarray = field(init=False)  # edges that are not part of the backdrop

    def __post_init__(self) -> None:
        self.edges = _content(self.image) & ~self.mask
        self.own = self.edges
        if self.backdrop is not None:
            self.own = self.edges & (cv2.absdiff(self.image, self.backdrop) > 14)

    @functools.cached_property
    def thumb(self) -> _Stretch:
        """A quarter-size copy, for ruling out most comparisons cheaply."""
        size = (self.image.shape[1] // 4, self.image.shape[0] // 4)
        mask = cv2.resize(self.mask.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST) > 0
        image, backdrop = (
            None if i is None else cv2.resize(i, size, interpolation=cv2.INTER_AREA) for i in (self.image, self.backdrop)
        )
        return _Stretch(self.first, self.last, self.picks, mask, image, backdrop)


class _FrameStore:
    """Mid-resolution samples, JPEG-packed in a temporary file."""

    def __init__(self) -> None:
        self._file = tempfile.TemporaryFile()
        self._index: list[tuple[int, int]] = []

    def add(self, frame: np.ndarray) -> None:
        data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
        self._index.append((self._file.seek(0, 2), len(data)))
        self._file.write(data)

    def median(self, indexes: list[int]) -> np.ndarray:
        frames = []
        for i in indexes:
            offset, size = self._index[i]
            self._file.seek(offset)
            data = np.frombuffer(self._file.read(size), np.uint8)
            frames.append(cv2.imdecode(data, cv2.IMREAD_GRAYSCALE))
        return median_image(frames)

    def close(self) -> None:
        self._file.close()


def median_image(frames: list[np.ndarray]) -> np.ndarray:
    if len(frames) == 1:
        return frames[0]
    stack = np.sort(np.stack(frames), axis=0)
    return stack[len(frames) // 2]


def detect(
    path: str,
    info: VideoInfo,
    options: Options = Options(),
    progress: Callable[[float], None] = lambda _: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> list[Slide]:
    step = max(STEP, info.duration / MAX_SAMPLES)
    mid = fit_size(info, MID_W)
    small = (SMALL_W, max(8, round(SMALL_W * mid[1] / mid[0])))
    expected = max(1, int(info.duration / step))

    store = _FrameStore()
    try:
        cells = []
        for frame in iter_samples(path, step, mid, cancelled):
            cells.append(cv2.resize(frame, small, interpolation=cv2.INTER_AREA))
            store.add(frame)
            if len(cells) % 20 == 0:
                progress(min(0.9, 0.9 * len(cells) / expected))
        if not cells:
            return []
        frames = np.stack(cells)
        del cells
        masks = _activity_masks(frames, step)
        spans = _split_drift(frames, masks, _cut(frames, masks, step), step)
        progress(0.93)

        backdrop = _backdrop(masks, store, spans)
        shows: list[tuple[int, int]] = []  # the spans with slides

        def stretches() -> Iterator[_Stretch]:
            for n, (first, last) in enumerate(spans):
                if cancelled():
                    raise Cancelled
                progress(0.93 + 0.06 * n / len(spans))
                s = _stretch(frames, masks, store, backdrop, first, last)
                if s.is_slide:
                    shows.append((first, last))
                yield s

        kept, clean = _merge(stretches(), options)
        if clean < 0.1:
            # A camera filming the screen: nothing looks like a clean slide, so
            # that verdict is useless here and everything is treated alike.
            kept, _ = _merge((_as_slide(s) for s in stretches()), options)
            shows = spans
        kept = _drop_repeats(kept, options)
        windows = speaker.find(frames, shows, lambda i: store.median([i]))
        progress(1.0)
    finally:
        store.close()

    return [
        Slide(
            s.first * step,
            (s.last + 1) * step,
            [i * step for i in s.picks],
            s.is_slide,
            [w.box for w in windows if s.is_slide and w.shown(s.image, speaker.rates(frames, s.picks))],
        )
        for s in kept
    ]


# --- step 1: what moves all the time -------------------------------------------------


def _activity_masks(frames: np.ndarray, step: float) -> np.ndarray:
    """For every sample, the blocks that keep moving around that time.

    Only samples of the same scene count: a lecturer who filled the frame a
    moment ago must not hide what happens on the slide that follows.
    """
    n, h, w = frames.shape
    bh, bw = -(-h // BLOCK), -(-w // BLOCK)
    changed = np.zeros((n, bh, bw), np.uint8)
    scene = np.zeros(n, np.int32)
    pad = ((0, bh * BLOCK - h), (0, bw * BLOCK - w))
    for i in range(1, n):
        cells = cv2.absdiff(frames[i], frames[i - 1]) > CELL_DIFF
        new_scene = np.count_nonzero(cells) > SCENE_CHANGE * h * w
        scene[i] = scene[i - 1] + new_scene
        if not new_scene:
            changed[i] = np.pad(cells, pad).reshape(bh, BLOCK, bw, BLOCK).any(axis=(1, 3))

    half = max(1, round(ACTIVE_WINDOW / step))
    total = np.zeros((n + 1, bh, bw), np.int32)
    np.cumsum(changed, axis=0, out=total[1:])
    masks = np.zeros((n, bh, bw), bool)
    starts, ends = np.searchsorted(scene, scene), np.searchsorted(scene, scene, "right")
    for i in range(n):
        lo, hi = max(starts[i], i - half), min(ends[i], i + half + 1)
        rate = (total[hi] - total[lo]) / (hi - lo)
        masks[i] = _fill_boxes(rate > ACTIVE_RATE)
    return masks


def _fill_boxes(active: np.ndarray) -> np.ndarray:
    """Grow moving blobs to their bounding boxes: webcam windows are rectangles."""
    if not active.any():
        return active
    out = np.zeros_like(active)
    joined = cv2.dilate(active.astype(np.uint8), np.ones((3, 3), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(joined)
    for x, y, bw, bh, area in stats[1:count]:
        if area > 12:  # ignore specks, a 1-block blob dilates to 9
            out[y : y + bh, x : x + bw] = True
    return out


# --- step 2: cut the timeline --------------------------------------------------------


def _median3(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    return np.maximum(np.minimum(a, b), np.minimum(np.maximum(a, b), c))


def _cells(mask: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Expand an activity mask from blocks to cells."""
    return mask.repeat(BLOCK, 0).repeat(BLOCK, 1)[: shape[0], : shape[1]]


def _differs(a: np.ndarray, b: np.ndarray, ignore: np.ndarray) -> int:
    return int(np.count_nonzero((cv2.absdiff(a, b) > CELL_DIFF) & ~ignore))


def _cut(frames: np.ndarray, masks: np.ndarray, step: float) -> list[tuple[int, int]]:
    """Split the samples into stretches (first, last) with lasting content."""
    n, *shape = frames.shape
    unstable = np.zeros(n, bool)
    for i in range(1, n):
        before = _median3(*(frames[max(0, i - k)] for k in (1, 2, 3)))
        after = _median3(*(frames[min(n - 1, i + k)] for k in (0, 1, 2)))
        unstable[i] = _differs(before, after, _cells(masks[i], shape)) >= MIN_CELLS

    # A clean cut at sample c marks c-1, c and c+1 as unstable.
    cuts: list[tuple[int, int]] = []  # (last sample before, first sample after)
    i = 1
    while i < n:
        if not unstable[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and unstable[j + 1]:
            j += 1
        if j - i < 3:
            jumps = [
                _differs(frames[k], frames[k - 1], _cells(masks[k], shape))
                for k in range(i, j + 1)
            ]
            c = i + int(np.argmax(jumps))
            cuts.append((c - 1, c))
        else:
            # A fade, or several changes in quick succession: keep the calm spots.
            cuts.append((i, i + 1))
            for k in range(i + 1, j):
                calm = _differs(frames[k], frames[k - 1], _cells(masks[k], shape)) < MIN_CELLS
                if not calm:
                    cuts.append((k - 1, k))
            cuts.append((j - 1, j))
        i = j + 1

    out, first = [], 0
    for before, after in cuts:
        if before >= first:
            out.append((first, before))
        first = max(first, after)
    out.append((first, n - 1))
    min_len = max(2, round(1.0 / step))
    return [s for s in out if s[1] - s[0] + 1 >= min_len] or [(0, n - 1)]


def _split_drift(
    frames: np.ndarray, masks: np.ndarray, spans: list[tuple[int, int]], step: float
) -> list[tuple[int, int]]:
    """Cut stretches whose content changed too slowly to be seen as a cut."""
    hop = max(3, round(4 / step))
    out = []
    for first, last in spans:
        start = first
        anchor = frames[min(last, first + 1)]
        for i in range(first + hop, last - 1, hop):
            now = _median3(frames[i - 1], frames[i], frames[i + 1])
            if _differs(anchor, now, _cells(masks[i], frames.shape[1:])) >= MIN_CELLS * 3:
                out.append((start, i - 1))
                start, anchor = i, now
        out.append((start, last))
    return out


def _pick(frames: np.ndarray, mask: np.ndarray, first: int, last: int) -> list[int]:
    """Samples that show the stretch's final content, spread over time."""
    if last - first >= 3:
        first, last = first + 1, last - 1  # stay clear of blended edges
    ignore = _cells(mask, frames.shape[1:])
    tail = range(max(first, last - 2), last + 1)
    final = median_image([frames[i] for i in tail])
    same = [i for i in range(first, last + 1) if _differs(frames[i], final, ignore) < MIN_CELLS * 2]
    same = same or list(tail)
    take = min(PICKS, len(same))
    return [same[k] for k in np.linspace(0, len(same) - 1, take).round().astype(int)]


def _backdrop(masks: np.ndarray, store: _FrameStore, spans: list[tuple[int, int]]) -> np.ndarray | None:
    """The picture that the slides have in common, or None with too few to tell."""
    still = [last for _, last in spans if masks[last].mean() < 0.15]
    if len(still) < 3:
        return None
    take = np.linspace(0, len(still) - 1, min(31, len(still))).round().astype(int)
    return store.median([still[i] for i in take])


def _stretch(
    frames: np.ndarray, masks: np.ndarray, store: _FrameStore, backdrop: np.ndarray | None, first: int, last: int
) -> _Stretch:
    picks = _pick(frames, masks[last], first, last)
    cells = _cells(masks[picks].any(axis=0), frames.shape[1:]).astype(np.uint8)
    image = store.median(picks)
    mask = cv2.resize(cells, image.shape[::-1], interpolation=cv2.INTER_NEAREST) > 0
    out = _Stretch(first, last, picks, mask, image, backdrop)
    out.is_slide = looks_like_slide(out.image, mask)
    return out


def _as_slide(s: _Stretch) -> _Stretch:
    s.is_slide = True
    return s


# --- step 3: compare content ---------------------------------------------------------


def _content(image: np.ndarray) -> np.ndarray:
    """Pixels on text and line work."""
    img = cv2.GaussianBlur(image, (3, 3), 0)
    grad = cv2.morphologyEx(img, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    return grad > 28


def contained(a: _Stretch, b: _Stretch) -> float:
    """Share of a's content that is still there, at the same place, in b.

    Local correlation, weighted to a's own strokes, so that new text next to old
    text does not matter, and neither does text that was dimmed or recolored.
    Only a's own content counts, against its own amount: on a textured background
    or a busy template, different text would otherwise look like a small change, and
    a banner that covers the channel's logo for a while would look like a big one.
    """
    ignore = a.mask | b.mask
    points = a.edges & ~ignore
    total = int(np.count_nonzero(points))
    if total == 0:
        return 1.0
    w = cv2.dilate(points.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(np.float32)
    fa, fb = a.image.astype(np.float32), b.image.astype(np.float32)

    def mean(x: np.ndarray) -> np.ndarray:
        return cv2.boxFilter(x, -1, (15, 15), normalize=False)

    sw = mean(w) + 1e-3
    ma, mb = mean(w * fa) / sw, mean(w * fb) / sw
    va = mean(w * fa * fa) / sw - ma * ma
    vb = mean(w * fb * fb) / sw - mb * mb
    cov = mean(w * fa * fb) / sw - ma * mb
    corr = np.abs(cov) / np.sqrt(np.maximum(va * vb, 1.0))
    alive = (corr > 0.6) & (vb > 6)
    lost = points & ~alive
    # Noise loses a stroke here and there; content that is gone is gone as a whole.
    near = (31, 31)
    kept = cv2.boxFilter((points & alive).astype(np.float32), -1, near, normalize=False)
    there = cv2.boxFilter(points.astype(np.float32), -1, near, normalize=False)
    gone = lost & (kept < 0.6 * there)
    own = a.own & ~ignore
    amount, little = int(np.count_nonzero(own)), int(LITTLE * a.image.size)
    if amount >= little:
        return 1 - np.count_nonzero(gone & own) / amount
    # Next to nothing of its own: this may be the slide that the backdrop shows.
    return max(0.0, 1 - np.count_nonzero(gone) / min(total, little))


def _merge(stretches: Iterator[_Stretch], options: Options) -> tuple[list[_Stretch], float]:
    """Join neighbours; also tells which share of the time looked like slides."""
    keep = options.keep_ratio
    clean = total = 0
    kept: list[_Stretch] = []
    for s in stretches:
        total += s.last - s.first + 1
        clean += (s.last - s.first + 1) * s.is_slide
        if s.is_slide and np.count_nonzero(s.edges) < 150:
            continue  # blank or faded-out screen
        last = kept[-1] if kept else None
        if last is None:
            kept.append(s)
        elif s.is_slide and last.is_slide:
            forward, back = contained(last, s), contained(s, last)
            if forward >= keep and (back >= keep or not options.keep_builds):
                s.first = last.first
                kept[-1] = s
            elif back >= keep and not options.keep_builds:
                last.last = s.last
            else:
                kept.append(s)
        else:
            kept.append(s)
    return kept, clean / max(1, total)


def _drop_repeats(stretches: list[_Stretch], options: Options) -> list[_Stretch]:
    keep = options.keep_ratio
    out: list[_Stretch] = []
    for s in stretches:
        if not s.is_slide:
            # One picture of each camera angle is plenty.
            if not any(contained(s.thumb, o.thumb) > 0.5 for o in out if not o.is_slide):
                out.append(s)
        else:
            for i, old in enumerate(out):
                if not old.is_slide:
                    continue
                if max(contained(s.thumb, old.thumb), contained(old.thumb, s.thumb)) < 0.6:
                    continue
                back, forward = contained(s, old), contained(old, s)
                if back >= keep and (forward >= keep or not options.keep_builds):
                    break  # nothing new on it
                if forward >= keep and not options.keep_builds and np.count_nonzero(old.own) > 0.5 * np.count_nonzero(s.own):
                    s.first, s.last = old.first, old.last
                    out[i] = s  # the slide came back with more on it
                    break
            else:
                out.append(s)
    return out


# --- step 4: slide or not ------------------------------------------------------------


def looks_like_slide(image: np.ndarray, mask: np.ndarray) -> bool:
    """Tell slides from camera shots.

    A picture that holds perfectly still is a slide, whatever is on it. Next to
    something that moves, the rest has to look drawn: a plain background or
    crisp strokes, which camera pictures do not have.
    """
    moving = mask.mean()
    if moving < 0.15:
        return True
    if moving > 0.6:
        return False
    seen = ~mask
    hist = np.bincount(image[seen], minlength=256) / np.count_nonzero(seen)
    plain = np.convolve(hist, np.ones(7), "same").max()
    grad = cv2.morphologyEx(image, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))[seen]
    crisp, soft = np.mean(grad > 60), np.mean((grad > 6) & (grad <= 60))
    return bool(plain > 0.45 or (crisp > 0.01 and crisp > 0.5 * soft))
