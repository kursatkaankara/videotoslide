"""Finds the small window that shows the lecturer, and covers it with a pattern.

A webcam window gives itself away in three ways: something in it keeps moving
while the slides around it change, its straight edges stay at the same place, and
camera noise makes even its background flicker. The movement tells where to look,
the edges and the flicker tell exactly how large the window is.
"""

from __future__ import annotations

import functools
import itertools
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

Box = tuple[float, float, float, float]  # left, top, right, bottom as shares of the picture

MOVE_DIFF = 3  # gray levels a cell must move between two samples to count
MOVE_RATE = 0.06  # share of samples in which the cells of a lecturer move
GROUP = 60  # samples of slide time that are looked at together
SIZES = 0.003, 0.3  # smallest and largest window, as shares of the picture
LEAST_TIME = 0.05  # share of the slide time in which the window has to be there
FLICKER = 0.04  # share of samples in which the still parts of a camera picture change at all
EDGE = 7  # gray levels across the border of a window
STILLS = 14  # pictures in which the borders are looked for


@dataclass
class Window:
    box: Box
    core: np.ndarray  # small resolution, True where the lecturer moves
    rate: float  # how much moves there while the window is shown
    look: np.ndarray  # the window's usual picture, middle resolution

    def shown(self, image: np.ndarray, moves: np.ndarray) -> bool:
        """Is the window there on this slide? `moves` holds the slide's own rates."""
        if moves[self.core].mean() > 0.3 * self.rate:
            return True
        left, top, right, bottom = _pixels(self.box, image)
        now = image[top:bottom, left:right].astype(np.float32)
        usual = self.look.astype(np.float32)
        now, usual = now - now.mean(), usual - usual.mean()
        return float((now * usual).sum()) > 0.6 * float(np.sqrt((now * now).sum() * (usual * usual).sum()) + 1)


def find(frames: np.ndarray, spans: list[tuple[int, int]], still: Callable[[int], np.ndarray]) -> list[Window]:
    """The lecturer's windows in the stretches (first, last) that show slides.

    `frames` are the small samples, `still` returns one in middle resolution.
    """
    spans = [(first, last) for first, last in spans if last > first]
    if not spans:
        return []
    moved = np.stack([_moves(frames, first, last) for first, last in spans])
    length = np.array([last - first for first, last in spans])

    # Look at the whole video first, then at parts of it: the window may move or be
    # there only for a while.
    groups, start = [slice(0, len(spans))], 0
    for n in range(len(spans)):
        if length[start : n + 1].sum() >= GROUP:
            groups.append(slice(start, n + 1))
            start = n + 1
    windows: list[Window] = []
    for group in groups:
        rates = moved[group].sum(axis=0) / length[group].sum()
        for core in _moving_areas(rates):
            box = _bounds(core)
            if any(_overlap(box, _bounds(w.core)) > 0.3 for w in windows):
                continue
            window = _window(frames, spans, moved, length, core, still)
            if window and not any(_overlap(window.box, w.box) > 0.3 for w in windows):
                windows.append(window)
    return windows


def rates(frames: np.ndarray, picks: list[int]) -> np.ndarray:
    first, last = min(picks), max(picks)
    return _moves(frames, first, last) / max(1, last - first)


def _moves(frames: np.ndarray, first: int, last: int, least: int = MOVE_DIFF) -> np.ndarray:
    count = np.zeros(frames.shape[1:], np.int32)
    for i in range(first + 1, last + 1):
        count += cv2.absdiff(frames[i], frames[i - 1]) > least
    return count


def _moving_areas(rates: np.ndarray) -> list[np.ndarray]:
    """Connected areas that keep moving, largest first."""
    busy = (rates > MOVE_RATE).astype(np.uint8)
    joined = cv2.morphologyEx(busy, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(joined)
    order = sorted(range(1, count), key=lambda n: -stats[n, cv2.CC_STAT_AREA])
    areas = [(labels == n) & (busy > 0) for n in order]
    return [a for a in areas if a.sum() >= SIZES[0] * a.size and _area(_bounds(a)) <= SIZES[1]]


def _window(
    frames: np.ndarray,
    spans: list[tuple[int, int]],
    moved: np.ndarray,
    length: np.ndarray,
    core: np.ndarray,
    still: Callable[[int], np.ndarray],
) -> Window | None:
    share = moved[:, core].mean(axis=1) / length
    active = share > max(0.5 * MOVE_RATE, 0.3 * np.percentile(share, 75))
    if not active.any():
        return None
    # A clip on a slide moves too, but it is gone with its slide. The lecturer
    # stays while everything else changes.
    outside = np.ones(core.shape, bool)
    left, top, right, bottom = _pixels(_bounds(core), core)
    outside[max(0, top - 4) : bottom + 4, max(0, left - 4) : right + 4] = False
    scenes: list[int] = []
    for n in np.flatnonzero(active):
        now = frames[spans[n][1]]
        if all(np.count_nonzero((cv2.absdiff(now, frames[s]) > 10) & outside) > 0.01 * now.size for s in scenes):
            scenes.append(spans[n][1])
    time = length[active].sum() / length.sum()
    if time < LEAST_TIME or not (len(scenes) >= 3 or (len(scenes) == 2 and time > 0.25) or time > 0.5):
        return None

    ends = [spans[n][1] for n in np.flatnonzero(active)]
    chosen = scenes if len(scenes) >= 4 else ends
    take = np.linspace(0, len(chosen) - 1, min(STILLS, len(chosen))).round().astype(int)
    stills = np.stack([still(chosen[i]) for i in take])
    changed = sum(_moves(frames, *spans[n], 0) for n in np.flatnonzero(active)) / length[active].sum()
    box = _fit(stills, core, cv2.medianBlur((changed > FLICKER).astype(np.uint8), 3))
    if not box:
        return None
    left, top, right, bottom = _pixels(box, stills[0])
    look = np.median(stills[:, top:bottom, left:right], axis=0).astype(np.uint8)
    return Window(box, core, float(share[active].mean()), look)


# --- the exact rectangle -------------------------------------------------------------


def _fit(stills: np.ndarray, core: np.ndarray, alive: np.ndarray) -> Box | None:
    """The rectangle around the moving area whose sides are lines in all stills.

    `alive` marks the cells that flicker: ideally those of the window, no others.
    None when that rectangle is too large: a film, or the lecturer in place of the slide.
    """
    h, w = stills.shape[1:]
    left, top, right, bottom = _pixels(_bounds(core), stills[0])
    cell = w / core.shape[1]
    slack = round(2 * cell)  # a moving cell may reach over the border
    upright, level = _lines(stills), _lines(stills.transpose(0, 2, 1)).T
    # The lecturer's body ends abruptly where the window does.
    for lines, cut, at in (
        (upright, _cut_off(core), left),
        (upright, _cut_off(core[:, ::-1]), right),
        (level.T, _cut_off(core.T), top),
        (level.T, _cut_off(core.T[:, ::-1]), bottom),
    ):
        near = slice(max(0, at - 1), at + 2)
        lines[:, near] = np.maximum(lines[:, near], 0.6 * cut)

    rows, cols = slice(top, bottom), slice(left, right)
    xs, ys = upright[rows].mean(axis=0), level[:, cols].mean(axis=1)
    lefts, rights = _peaks(xs, 0, left + slack), _peaks(xs, right - slack, w)
    tops, bottoms = _peaks(ys, 0, top + slack), _peaks(ys, bottom - slack, h)

    # Running sums make the share of a line that is really there cheap to look up.
    down = np.vstack([np.zeros((1, w + 1)), np.cumsum(np.pad(upright, ((0, 0), (0, 1))), axis=0)])
    across = np.hstack([np.zeros((h + 1, 1)), np.cumsum(np.pad(level, ((0, 1), (0, 0))), axis=1)])

    def side(sums: np.ndarray, a: int, b: int, at: int, end: int) -> float:
        if at in (0, end):
            return 0.65  # the edge of the picture is a border too, though a weaker clue
        trim = (b - a) // 10  # corners may be round
        return (sums[b - trim] - sums[a + trim]) / max(1, b - a - 2 * trim)

    def flickers(x0: float, y0: float, x1: float, y1: float) -> float:
        part = alive[max(0, round(y0)) : max(0, round(y1)), max(0, round(x0)) : max(0, round(x1))]
        return float(part.mean()) if part.size else 0.0

    def alone(x0: float, y0: float, x1: float, y1: float) -> float:
        """How well (-1 to 1) the flicker just inside the sides stops outside them."""
        strips = [((x0, y0, x0 + 2, y1), (x0 - 3, y0, x0 - 1, y1)), ((x1 - 2, y0, x1, y1), (x1 + 1, y0, x1 + 3, y1))]
        strips += [((x0, y0, x1, y0 + 2), (x0, y0 - 3, x1, y0 - 1)), ((x0, y1 - 2, x1, y1), (x0, y1 + 1, x1, y1 + 3))]
        return sum(flickers(*inside) - flickers(*outside) for inside, outside in strips) / 4

    best, found = 0.8, None
    least, most = (right - left) * (bottom - top), SIZES[1] * w * h
    for x0, x1, y0, y1 in itertools.product(lefts, rights, tops, bottoms):
        size = (x1 - x0) * (y1 - y0)
        if x1 - x0 < 24 or y1 - y0 < 24 or size > 8 * least:
            continue
        sides = (
            side(down[:, x0], y0, y1, x0, w),
            side(down[:, x1], y0, y1, x1, w),
            side(across[y0], x0, x1, y0, h),
            side(across[y1], x0, x1, y1, h),
        )
        if min(sides) < (0.4 if size <= most else 0.8):
            continue
        score = min(sides) + sum(sides) / 4 + 0.5 * alone(*(v / cell for v in (x0, y0, x1, y1)))
        # Of a window in a frame in a window, the innermost.
        score -= 0.15 * np.log2(max(1, size / least))
        if score > best:
            best, found = score, (x0, y0, x1, y1)
    if not found:
        # No border, such as a lecturer cut out of the background.
        mx, my = (right - left) // 8 + slack, (bottom - top) // 8 + slack
        found = (left - mx, top - my, right + mx, bottom + my)
    x0, y0, x1, y1 = found
    if (x1 - x0) * (y1 - y0) > most:
        return None
    margin = max(2, w // 400)
    return max(0, x0 - margin) / w, max(0, y0 - margin) / h, min(w, x1 + margin) / w, min(h, y1 + margin) / h


def _lines(stills: np.ndarray) -> np.ndarray:
    """How surely (0 to 1) brightness always steps from left to right at each point."""
    often = np.zeros(stills.shape[1:], np.float32)
    total = np.zeros(stills.shape[1:], np.float32)
    for image in stills.astype(np.float32):
        step = np.zeros(image.shape, np.float32)
        step[:, 1:-1] = image[:, 2:] - image[:, :-2]
        often += np.abs(step) > EDGE
        total += step
    # A faint border drowns in the noise of one picture, but not in that of many.
    sure = np.maximum(often / len(stills), np.minimum(1, np.abs(total) / len(stills) / EDGE))
    return cv2.dilate(sure, np.ones((1, 3), np.uint8))


def _cut_off(core: np.ndarray) -> float:
    """How abruptly (0 to 1) the moving area ends on its left side."""
    first = int(np.flatnonzero(core.any(axis=0))[0])
    height = np.count_nonzero(core.any(axis=1))
    return min(1.0, max(0.0, 2.5 * np.count_nonzero(core[:, first : first + 2].all(axis=1)) / height - 0.5))


def _peaks(profile: np.ndarray, start: int, stop: int, most: int = 9) -> list[int]:
    """The likeliest places of a border, and the edge of the picture."""
    start, stop = max(0, start), min(len(profile), stop)
    values = profile[start:stop].copy()
    out = [0] if start == 0 else [len(profile)]
    while len(out) <= most and len(values) and values.max() > 0.3:
        at = int(np.argmax(values))
        out.append(start + at)
        values[max(0, at - 4) : at + 5] = 0
    return out


# --- the pattern ---------------------------------------------------------------------


def cover(image: np.ndarray, boxes: list[Box]) -> np.ndarray:
    """A copy with a tile pattern of eight-pointed stars over the boxes."""
    image = image.copy()
    for box in boxes:
        left, top, right, bottom = _pixels(box, image)
        if right > left and bottom > top:
            image[top:bottom, left:right] = _tiles(right - left, bottom - top)
    return image


@functools.lru_cache(maxsize=16)
def _tiles(width: int, height: int) -> np.ndarray:
    fine = 2  # drawn larger, then reduced, for smooth lines
    w, h = width * fine, height * fine
    out = np.full((h, w, 3), (222, 228, 221), np.uint8)
    pitch = min(w, h) / 4
    angles = np.arange(16) * np.pi / 8
    reach = np.where(np.arange(16) % 2, np.cos(np.pi / 4) / np.cos(np.pi / 8), 1.0)
    star = np.stack([np.cos(angles) * reach, np.sin(angles) * reach], axis=1)
    line = max(1, round(pitch / 28))
    # The middle of the pattern is the middle of the window.
    for x in np.arange(w / 2 % pitch - pitch, w + pitch, pitch):
        for y in np.arange(h / 2 % pitch - pitch, h + pitch, pitch):
            for size, fill in ((0.5, (196, 208, 192)), (0.27, (222, 228, 221))):
                points = np.rint(star * size * pitch + (x, y)).astype(np.int32)
                cv2.fillPoly(out, [points], fill)
                cv2.polylines(out, [points], True, (158, 176, 150), line)
    cv2.rectangle(out, (0, 0), (w - 1, h - 1), (158, 176, 150), 2 * line)
    return cv2.resize(out, (width, height), interpolation=cv2.INTER_AREA)


# --- small helpers -------------------------------------------------------------------


def _bounds(area: np.ndarray) -> Box:
    rows, cols = np.flatnonzero(area.any(axis=1)), np.flatnonzero(area.any(axis=0))
    h, w = area.shape
    return cols[0] / w, rows[0] / h, (cols[-1] + 1) / w, (rows[-1] + 1) / h


def _pixels(box: Box, image: np.ndarray) -> tuple[int, int, int, int]:
    h, w = image.shape[:2]
    return round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)


def _area(box: Box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap(a: Box, b: Box) -> float:
    """Shared area as a share of the smaller box."""
    shared = _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))
    return shared / max(1e-9, min(_area(a), _area(b)))
