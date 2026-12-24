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


def test_speaker_is_offered_but_not_chosen(tmp_path):
    scenes = [Scene(6, slide(0)), Scene(12, None), Scene(6, slide(1)), Scene(8, None), Scene(6, slide(2))]
    path = Lecture(scenes).write(tmp_path / "v.mp4")
    everything = detector.detect(str(path), video.probe(str(path)))
    assert sum(s.is_slide for s in everything) == 3
    assert sum(not s.is_slide for s in everything) <= 1  # one per camera angle


def test_slide_or_camera_shot():
    shot = cv2.resize(cv2.cvtColor(speaker(3), cv2.COLOR_BGR2GRAY), (960, 540))
    page = cv2.resize(cv2.cvtColor(slide(1), cv2.COLOR_BGR2GRAY), (960, 540))
    moving = np.zeros((540, 960), bool)
    assert detector.looks_like_slide(shot, moving)  # a still photograph on a slide
    moving[100:, 300:700] = True
    assert not detector.looks_like_slide(shot, moving)
    assert detector.looks_like_slide(page, moving)


def test_sparse_text_on_a_textured_background(tmp_path):
    """From a real lecture: chalk text on a photographed blackboard."""
    noise = np.random.default_rng(1).normal(0, 1, (H, W)).astype(np.float32)
    board = 90 + 260 * cv2.GaussianBlur(noise, (0, 0), 3) + np.linspace(-40, 40, W)

    def page(text):
        img = np.clip(board, 0, 255).astype(np.uint8)[:, :, None].repeat(3, 2)
        cv2.putText(img, text, (160, 330), cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 2, (235, 235, 235), 3, cv2.LINE_AA)
        return img

    pages = [page(t) for t in ("Veri: rakam ve simge", "Bilgi: islenmis veri", "Evren ve orneklem")]
    _, images = found(Lecture([Scene(5, p) for p in pages]).write(tmp_path / "v.mp4", crf=24))
    assert [int(np.argmin([same(i, p) for p in pages])) for i in images] == [0, 1, 2]


def test_banner_over_the_logo_is_not_a_new_slide(tmp_path):
    """From a real lecture: a "subscribe" banner covers the channel's logo now and then."""

    def page(topic, banner):
        img = slide(topic)
        cv2.rectangle(img, (900, 0), (W, H), (30, 20, 20), -1)
        for y in range(230, 680, 50):
            cv2.putText(img, "Kanal bilgisi ve ders adi", (910, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2, cv2.LINE_AA)
        if banner:
            cv2.rectangle(img, (920, 110), (1260, 170), (255, 255, 255), -1)
            cv2.putText(img, "ABONE OL", (980, 155), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (60, 60, 60), 3, cv2.LINE_AA)
        else:
            cv2.putText(img, "LOGO", (960, 165), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (230, 230, 230), 7, cv2.LINE_AA)
        return img

    shown = [(0, 0), (1, 0), (1, 1), (1, 0), (2, 0), (3, 1), (3, 0), (4, 0)]
    scenes = [Scene(4, page(topic, banner)) for topic, banner in shown]
    _, images = found(Lecture(scenes).write(tmp_path / "v.mp4"))
    left = [slide(n)[:, :890] for n in range(5)]
    assert [int(np.argmin([cv2.absdiff(i[:, :890], p).mean() for p in left])) for i in images] == [0, 1, 2, 3, 4]


def test_speaker_before_a_slide_hides_nothing(tmp_path):
    """The lecturer fills the frame, then text appears where they stood."""

    def page(text):
        img = np.full((H, W, 3), 245, np.uint8)
        cv2.putText(img, text, (500, 400), cv2.FONT_HERSHEY_SIMPLEX, 2, (40, 40, 40), 4, cv2.LINE_AA)
        return img

    pages = [page(t) for t in ("Evren", "Birim", "Veri")]
    scenes = [Scene(15, None), *(Scene(4, p) for p in pages), Scene(15, None)]
    _, images = found(Lecture(scenes).write(tmp_path / "v.mp4"))
    assert [int(np.argmin([same(i, p) for p in pages])) for i in images] == [0, 1, 2]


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
