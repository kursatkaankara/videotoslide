import json
import time
import urllib.error
import urllib.request

import cv2
import numpy as np
import pytest
from pypdf import PdfReader

from videotoslide import jobs, youtube
from videotoslide.jobs import RUNNING, Job, Manager, UserError
from videotoslide.server import Api, Native, serve
from videotoslide.settings import Settings


def finish(job: Job, seconds: float = 60) -> Job:
    end = time.time() + seconds
    while job.status == "queued" or job.status in RUNNING:
        assert time.time() < end, job.status
        time.sleep(0.05)
    return job


@pytest.fixture
def manager():
    m = Manager(Settings.load())
    yield m
    m.close()


@pytest.fixture
def client(manager, lecture_file):
    server, address = serve(Api(manager, Native(pick_videos=lambda: [str(lecture_file)])))

    def call(route, body=None):
        data = None if body is None else json.dumps(body).encode()
        with urllib.request.urlopen(urllib.request.Request(address + route, data)) as r:
            raw = r.read()
            return json.loads(raw) if r.headers["Content-Type"] == "application/json" else raw

    call.address = address
    yield call
    server.shutdown()


def test_from_video_to_pdf_and_review(client, manager, home):
    (job_id,) = client("add_files", {})["ids"]
    job = finish(manager.get(job_id))
    assert (job.status, job.error) == ("done", "")
    pdf = home / "Downloads" / "Ders 1 Türev.pdf"
    assert job.pdf_path == str(pdf)
    assert len(PdfReader(pdf).pages) == 3

    slides = client(f"state/{job_id}")["slides"]
    assert [s["selected"] for s in slides if s["is_slide"]] == [True] * 3
    assert client(f"picture/{job_id}/{slides[0]['id']}/thumb")[:2] == b"\xff\xd8"

    client("select", {"job": job_id, "choice": {slides[0]["id"]: False}})
    client("crop", {"job": job_id, "quad": [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]})
    client("add_frame", {"job": job_id, "time": "0:07"})
    assert client(f"state/{job_id}")["jobs"][0]["dirty"]
    client("save", {"job": job_id})
    finish(job)
    pages = PdfReader(pdf).pages
    assert len(pages) == 3
    assert pages[0].images[0].image.size == (640, 360)
    assert len(list(pdf.parent.iterdir())) == 1  # updated, not duplicated

    client("remove", {"job": job_id})
    assert not job.folder.exists()
    assert pdf.exists()


def test_covering_the_lecturer_is_a_choice(client, manager, home):
    """Off at first; switching it changes the pictures and the PDF, not the slides."""

    def corner(picture: bytes) -> np.ndarray:
        image = cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_COLOR)
        assert image.shape[:2] == (720, 1280)
        return image[540:680, 960:1240].astype(int)

    def page_corner() -> np.ndarray:
        return corner(PdfReader(job.pdf_path).pages[0].images[0].data)

    (job_id,) = client("add_files", {})["ids"]
    job = finish(manager.get(job_id))
    state = client(f"state/{job_id}")
    assert state["settings"]["hide_speaker"] is False
    first = state["slides"][0]
    assert [bool(s["speakers"]) for s in state["slides"] if s["is_slide"]] == [True] * 3
    plain = corner(client(f"picture/{job_id}/{first['id']}/full"))
    covered = corner(client(f"picture/{job_id}/{first['id']}/full/covered"))
    assert np.abs(plain - covered).mean() > 20
    assert np.abs(page_corner() - plain).mean() < 3

    client("settings", {"hide_speaker": True})
    assert Settings.load().hide_speaker
    added = client("add_frame", {"job": job_id, "time": "0:14"})
    assert added["speakers"] == first["speakers"]
    assert client(f"state/{job_id}")["jobs"][0]["dirty"]
    client("save", {"job": job_id})
    finish(job)
    assert np.abs(page_corner() - covered).mean() < 3
    assert not job.dirty

    client("settings", {"hide_speaker": False})
    assert job.dirty
    client("save", {"job": job_id})
    finish(job)
    assert np.abs(page_corner() - plain).mean() < 3


def test_existing_files_are_not_overwritten(manager, lecture_file, home):
    mine = home / "Downloads" / "Ders 1 Türev.pdf"
    mine.write_text("mine")
    job = finish(manager.add_file(str(lecture_file)))
    assert job.pdf_path.endswith("Ders 1 Türev (2).pdf")
    assert mine.read_text() == "mine"


def test_errors_reach_the_window(client, manager, tmp_path):
    for route, body, part in [
        ("add", {"text": "merhaba"}, "bağlantı"),
        ("save", {"job": 99}, "listede yok"),
        ("nope", {}, "Bilinmeyen"),
    ]:
        with pytest.raises(urllib.error.HTTPError) as e:
            client(route, body)
        assert part in json.loads(e.value.read())["error"]

    broken = tmp_path / "bozuk.mp4"
    broken.write_text("not a video")
    job = finish(manager.add_file(str(broken)))
    assert job.status == "error"
    assert "görüntü" in job.error


def test_address_needs_the_token(client):
    base = client.address.rsplit("/", 2)[0]
    for path in ("/", "/wrong/state/"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + path)
        assert e.value.code == 404


def test_link_playlist_and_retry(manager, lecture_file, monkeypatch):
    def lookup(url, cookies=""):
        if "list" in url:
            return {"_type": "playlist", "entries": [{"url": f"https://youtu.be/{n}", "title": n} for n in "ab"]}
        return {"id": url[-1], "title": f"Video {url[-1]}", "extractor_key": "Youtube",
                "description": "Slaytlar: https://okul.edu.tr/a.pdf"}  # fmt: skip

    tries = []

    def download(url, folder, height, cookies, progress, cancelled):
        tries.append(url)
        if len(tries) == 1:
            raise youtube.DownloadFailed("eski motor", retry=True)
        target = folder / "video.mp4"
        target.write_bytes(lecture_file.read_bytes())
        return target

    monkeypatch.setattr(youtube, "lookup", lookup)
    monkeypatch.setattr(youtube, "download", download)
    monkeypatch.setattr(jobs.engine, "update", lambda force: True)
    manager.add_links("https://youtube.com/playlist?list=1")
    end = time.time() + 10
    while len(manager.jobs) != 2 and time.time() < end:
        time.sleep(0.02)
    done = [finish(j) for j in manager.jobs]
    assert [(j.title, j.status, j.video_id) for j in done] == [("Video a", "done", "a"), ("Video b", "done", "b")]
    assert done[0].slide_links == ["https://okul.edu.tr/a.pdf"]
    assert tries == ["https://youtu.be/a", "https://youtu.be/a", "https://youtu.be/b"]
    with pytest.raises(UserError):
        manager.add_links("https://youtu.be/a")


def test_cancel_and_start_again(manager, lecture_file):
    first, second = manager.add_file(str(lecture_file)), manager.add_file(str(lecture_file))
    manager.cancel(second)
    assert second.status == "cancelled"
    while first.status != "analyzing":
        time.sleep(0.01)
    manager.cancel(first)
    assert finish(first).status == "cancelled"
    manager.retry(first)
    assert finish(first).status == "done"


def test_settings_are_kept_and_checked(home):
    s = Settings.load()
    assert s.output_dir == str(home / "Downloads")
    s.change({"max_height": 2160, "sensitivity": 9, "cookies": "chrome", "output_dir": "/yok", "keep_builds": True})
    again = Settings.load()
    assert (again.max_height, again.sensitivity, again.cookies, again.keep_builds) == (2160, 1, "chrome", True)
    assert again.output_dir == str(home / "Downloads")


def test_names_and_times():
    assert jobs.safe_name("Ders 1: Limit/Türev?  ") == "Ders 1 Limit Türev"
    assert jobs.safe_name("???") == "Slaytlar"
    assert len(jobs.safe_name("ş" * 300).encode()) <= 180
    assert (jobs.clock(65), jobs.clock(3725)) == ("1:05", "1:02:05")
    assert (jobs.parse_clock("1:05"), jobs.parse_clock("1:02:05"), jobs.parse_clock("90")) == (65, 3725, 90)
    for bad in ("abc", "", "1::2", "1:2:3:4"):
        with pytest.raises(UserError):
            jobs.parse_clock(bad)
