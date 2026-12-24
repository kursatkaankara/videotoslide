import hashlib
import http.server
import io
import json
import sys
import threading
import zipfile
from functools import partial

import pytest

from videotoslide import engine, youtube
from videotoslide.server import newer


def test_parse_links():
    text = """Ders 1: https://www.youtube.com/watch?v=abc123&t=5s, sonra youtu.be/xyz.
    https://youtube.com/playlist?list=PL1 https://www.youtube.com/watch?v=abc123&t=5s merhaba.com"""
    assert youtube.parse_links(text) == [
        "https://www.youtube.com/watch?v=abc123&t=5s",
        "https://youtu.be/xyz",
        "https://youtube.com/playlist?list=PL1",
    ]
    assert youtube.parse_links("bağlantı yok") == []


def test_slide_links():
    text = """Slaytlar: https://drive.google.com/file/d/1/view
    Kanal: https://youtube.com/@kanal
    Instagram: https://instagram.com/hoca
    https://okul.edu.tr/ders1.pdf
    Bu slaytın videosu: https://youtu.be/abc"""
    assert youtube.slide_links(text) == [
        "https://drive.google.com/file/d/1/view",
        "https://okul.edu.tr/ders1.pdf",
    ]


@pytest.mark.parametrize(
    ("error", "part", "retry"),
    [
        ("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies", "doğrulama istiyor", False),
        ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "herkese açık değil", False),
        ("ERROR: [youtube] x: Video unavailable", "bulunamadı", False),
        ("<urlopen error [Errno 8] nodename nor servname provided>", "İnternet", False),
        ("ERROR: [youtube] x: nsig extraction failed", "nsig extraction failed", True),
    ],
)
def test_errors_are_explained(error, part, retry):
    failed = youtube._explain(Exception(error))
    assert part in str(failed)
    assert failed.retry is retry


def test_downloads_with_the_real_yt_dlp(lecture_file, tmp_path):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=lecture_file.parent))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        (lecture_file.parent / "ders.mp4").write_bytes(lecture_file.read_bytes())
        url = f"http://127.0.0.1:{server.server_port}/ders.mp4"
        assert youtube.lookup(url)["title"] == "ders"
        seen = []
        path = youtube.download(url, tmp_path, 1080, progress=lambda p: seen.append(p.fraction))
        assert path.read_bytes() == lecture_file.read_bytes()
        assert seen[-1] == 1.0
        with pytest.raises(youtube.Cancelled):
            (tmp_path / "b").mkdir()
            youtube.download(url, tmp_path / "b", 1080, cancelled=lambda: True)
    finally:
        server.shutdown()


def fake_pypi(monkeypatch, version, code, tamper=False):
    def wheel(files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        return buffer.getvalue()

    core = wheel({
        "yt_dlp/__init__.py": code,
        f"yt_dlp-{version}.dist-info/METADATA": 'Requires-Dist: yt-dlp-ejs==9.9.9; extra == "default"\n',
    })  # fmt: skip
    ejs = wheel({"yt_dlp_ejs/__init__.py": "v = '9.9.9'"})

    def release(data, url):
        digest = "0" * 64 if tamper else hashlib.sha256(data).hexdigest()
        files = [{"filename": "x-py3-none-any.whl", "url": url, "digests": {"sha256": digest}}]
        return json.dumps({"info": {"version": version}, "urls": files}).encode()

    pages = {
        "https://pypi.org/pypi/yt-dlp/json": release(core, "core"),
        "https://pypi.org/pypi/yt-dlp-ejs/9.9.9/json": release(ejs, "ejs"),
        "core": core,
        "ejs": ejs,
    }
    monkeypatch.setattr(engine, "fetch", lambda url, timeout=0: pages[url])


@pytest.fixture
def clean_engine():
    engine.load()
    yield
    sys.path[:] = [p for p in sys.path if "/engine/" not in p]
    engine._forget()
    engine._loaded_from = None


def test_engine_updates_itself(monkeypatch, clean_engine):
    shipped = engine.version()
    fake_pypi(monkeypatch, shipped, "")
    assert not engine.update(force=True)  # already current
    fake_pypi(monkeypatch, "2999.1.2", "fresh = True")
    assert not engine.update()  # looked a moment ago
    assert engine.update(force=True)
    assert engine.version() == "2999.1.2"
    assert engine.load().fresh


def test_broken_engine_falls_back(monkeypatch, clean_engine):
    shipped = engine.version()
    fake_pypi(monkeypatch, "2999.1.2", "import does_not_exist")
    assert engine.update(force=True)
    assert engine.load().version.__version__ == engine.load().version.__version__
    assert engine.version() == shipped


def test_tampered_engine_is_refused(monkeypatch, clean_engine):
    shipped = engine.version()
    fake_pypi(monkeypatch, "2999.1.2", "", tamper=True)
    with pytest.raises(ValueError):
        engine.update(force=True)
    assert engine.version() == shipped


def test_newer():
    assert newer("1.0.10", "1.0.9")
    assert not newer("1.0.9", "1.0.9")
    assert not newer("1.0.9", "0.0.0-dev")
