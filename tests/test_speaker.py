import cv2
import numpy as np
import pytest
from synth import Lecture, Scene, W, H, slide, speaker

from videotoslide import detector, video
from videotoslide.speaker import cover

SCENES = [Scene(5, slide(n, 4, figure=n % 2 == 1)) for n in range(6)]


def windows(lecture, path):
    """The slides found, and the lecturer's windows on them in pixels."""
    file = str(lecture.write(path / "v.mp4"))
    slides = [s for s in detector.detect(file, video.probe(file)) if s.is_slide]
    return slides, [[tuple(round(v * n) for v, n in zip(b, (W, H, W, H), strict=True)) for b in s.speakers] for s in slides]


class Placed(Lecture):
    """Shows the lecturer where `place(t)` says: left, top, width, height or None."""

    def compose(self, content, t):
        out = content.copy()
        if where := self.place(t):
            x, y, w, h = where
            out[y : y + h, x : x + w] = speaker(t, (w, h))
        return out


def test_window_is_covered_to_its_edges(tmp_path):
    lecture = Placed(SCENES)
    lecture.place = lambda t: (960, 0, 320, 180)  # like a Zoom recording
    slides, found = windows(lecture, tmp_path)
    assert len(slides) == 6
    for ((left, top, right, bottom),) in found:
        assert 950 <= left <= 960 and top == 0 and right == W and 180 <= bottom <= 190


def test_window_beside_the_slide(tmp_path):
    _, found = windows(Lecture(SCENES, "side"), tmp_path)
    assert len(found) == 6
    for ((left, top, right, bottom),) in found:
        assert 969 <= left <= 979 and 190 <= top <= 200 and 1260 <= right <= 1270 and 520 <= bottom <= 530


def test_only_slides_that_show_the_lecturer_are_covered(tmp_path):
    """The window is not there at first, then in one corner, then in another."""

    def place(t):
        return None if t < 10 else (960, 0, 320, 180) if t < 20 else (20, 520, 320, 180)

    lecture = Placed([Scene(5, slide(n)) for n in range(6)])
    lecture.place = place
    slides, found = windows(lecture, tmp_path)
    assert len(slides) == 6
    for s, boxes in zip(slides, found, strict=True):
        x = place(s.picks[0])
        assert [abs(b[0] - x[0]) < 12 and abs(b[1] - x[1]) < 12 for b in boxes] == [True] * bool(x)


def test_lecturer_without_a_frame(tmp_path):
    """Cut out of the background, as with a virtual background."""

    class CutOut(Lecture):
        def compose(self, content, t):
            out = content.copy()
            person = speaker(t, (480, 270))
            shape = cv2.medianBlur((cv2.absdiff(person, wall).max(axis=2) > 30).astype(np.uint8), 7) > 0
            out[450:720, 800:1280][shape] = person[shape]
            changed[450:720, 800:1280] |= shape
            return out

    wall = np.median([speaker(t, (480, 270)) for t in np.arange(0, 70, 1.7)], axis=0).astype(np.uint8)
    wall[:] = wall[:, :60].mean(axis=(0, 1))
    changed = np.zeros((H, W), bool)
    _, found = windows(CutOut(SCENES), tmp_path)
    assert len(found) == 6
    for ((left, top, right, bottom),) in found:
        assert (right - left) * (bottom - top) < 0.25 * W * H
        assert changed[top:bottom, left:right].sum() > 0.95 * changed.sum()


@pytest.mark.parametrize("case", ["cursor", "clip", "builds"])
def test_nothing_to_cover(tmp_path, case):
    """A mouse pointer, a film on one slide and appearing bullets are no lecturers."""
    lecture = Placed(SCENES, cursor=True)
    lecture.place = lambda t: None
    if case == "cursor":
        lecture = Lecture(SCENES, "full", cursor=True)
    elif case == "clip":
        lecture.place = lambda t: (700, 200, 480, 270) if 10 < t < 15 else None
    else:
        lecture.scenes = [Scene(1.5, slide(n, k)) for n in range(5) for k in (1, 2, 3, 4)]
    _, found = windows(lecture, tmp_path)
    assert found and not any(found)


def test_cover_changes_only_the_window():
    page = slide(1)
    before = page.copy()
    image = cover(page, [(0.75, 0, 1, 0.25)])
    assert (page == before).all()
    assert (image[:180, 960:] != page[:180, 960:]).any(axis=2).mean() > 0.99
    image[:180, 960:] = page[:180, 960:]
    assert (image == page).all()
