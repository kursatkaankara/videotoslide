import cv2
import numpy as np
import pytest
from synth import Lecture, Scene, W, H, font, slide, speaker, standard_lecture

from videotoslide import detector, video


def same(a: np.ndarray, b: np.ndarray) -> float:
    """Mean difference, leaving out the corner where the webcam sits."""
    diff = cv2.absdiff(a, b).astype(float)
    diff[H - 210 :, W - 350 :] = 0
    return diff.mean()


def closest(image: np.ndarray, options: list[np.ndarray]) -> int:
    """Which picture this is. The codec alone accounts for a difference near 2."""
    distances = [same(image, o) for o in options]
    assert min(distances) < 2.5
    return int(np.argmin(distances))


def found(path, options=detector.Options()):
    info = video.probe(str(path))
    slides = [s for s in detector.detect(str(path), info, options) if s.is_slide]
    return slides, [
        detector.median_image([video.grab_frame(str(path), t, info) for t in s.picks]) for s in slides
    ]


@pytest.mark.parametrize(("layout", "cursor"), [("full", False), ("full", True), ("overlay", True)])
def test_finds_each_slide_once_in_its_final_state(tmp_path, layout, cursor):
    lecture = standard_lecture(layout, cursor)
    _, images = found(lecture.write(tmp_path / "v.mp4"))
    assert [closest(i, lecture.expected) for i in images] == list(range(6))
    # The second slide is built up bullet by bullet; only the full one counts.
    steps = [slide(1, 1), slide(1, 3), slide(1, 4), slide(1, 4, figure=True)]
    assert closest(images[1], steps) == 3


def test_slide_beside_the_speaker(tmp_path):
    lecture = standard_lecture("side", True)
    slides, _ = found(lecture.write(tmp_path / "v.mp4"))
    assert len(slides) == len(lecture.expected)


def test_every_build_step_on_request(tmp_path):
    path = Lecture([Scene(4, slide(1, n)) for n in (1, 2, 3, 4)]).write(tmp_path / "v.mp4")
    assert len(found(path)[0]) == 1
    assert len(found(path, detector.Options(keep_builds=True))[0]) == 4


def test_last_bullet_shown_briefly_is_kept(tmp_path):
    path = Lecture([Scene(6, slide(1, 3)), Scene(1.5, slide(1, 4)), Scene(5, slide(2))]).write(tmp_path / "v.mp4")
    _, images = found(path)
    assert len(images) == 2
    assert closest(images[0], [slide(1, 2), slide(1, 3), slide(1, 4)]) == 2


def test_quick_slides_are_not_mixed(tmp_path):
    path = Lecture([Scene(2, slide(n)) for n in range(6)]).write(tmp_path / "v.mp4")
    _, images = found(path)
    assert [closest(i, [slide(n) for n in range(6)]) for i in images] == list(range(6))


def test_speaker_is_not_a_slide():
    shot = cv2.resize(cv2.cvtColor(speaker(3), cv2.COLOR_BGR2GRAY), (960, 540))
    page = cv2.resize(cv2.cvtColor(slide(1), cv2.COLOR_BGR2GRAY), (960, 540))
    nothing = np.zeros((540, 960), bool)
    assert not detector.looks_like_slide(shot, nothing)
    assert detector.looks_like_slide(page, nothing)


def test_samples_and_grabs_show_the_same_moment(tmp_path):
    """The analysis and the final pictures must agree on what time it is."""
    from PIL import Image, ImageDraw

    def number(n):
        img = Image.new("RGB", (W, H), "white")
        ImageDraw.Draw(img).text((500, 250), str(n), font=font(200), fill="black")
        return np.array(img)

    path = tmp_path / "v.mp4"
    Lecture([Scene(0.1, number(n)) for n in range(40)]).write(path, crf=15)
    info = video.probe(str(path))
    for n, sample in enumerate(video.iter_samples(str(path), 0.5, (W, H))):
        grab = cv2.cvtColor(video.grab_frame(str(path), n * 0.5, info), cv2.COLOR_BGR2GRAY)
        shown = [cv2.cvtColor(number(k), cv2.COLOR_BGR2GRAY) for k in range(n * 5 - 2, n * 5 + 3)]
        for frame in (sample, grab):
            assert np.argmin([cv2.absdiff(frame, s).mean() for s in shown]) == 2


def test_cancel(lecture_file):
    with pytest.raises(video.Cancelled):
        detector.detect(str(lecture_file), video.probe(str(lecture_file)), cancelled=lambda: True)
