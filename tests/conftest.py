import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]


@pytest.fixture(autouse=True)
def home(tmp_path_factory, monkeypatch):
    """Keep every test away from the real user folders."""
    folder = tmp_path_factory.mktemp("home")
    (folder / "Downloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    return folder


@pytest.fixture(scope="session")
def lecture_file(tmp_path_factory):
    """A 34 second lecture: a build, a webcam window, a repeat; three slides."""
    from synth import Lecture, Scene, slide

    scenes = [
        Scene(6, slide(0)),
        Scene(3, slide(1, 2)),
        Scene(6, slide(1, 4, figure=True)),
        Scene(5, slide(0)),
        Scene(7, None),
        Scene(7, slide(2), fade=0.6),
    ]
    path = tmp_path_factory.mktemp("video") / "Ders 1: Türev.mp4"
    return Lecture(scenes, "overlay", True).write(path)
