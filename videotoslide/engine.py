"""Loads yt-dlp and keeps it current.

YouTube changes often and an old yt-dlp soon stops working, so the app does not
depend on a new release of itself: it looks for a newer yt-dlp on PyPI, checks
the published SHA-256 and keeps it next to the user's data. When a downloaded
copy cannot be imported, the one shipped with the app is used.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import ssl
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from types import ModuleType

from .paths import bundle_dir, data_dir, is_frozen

CHECK_EVERY = 12 * 3600
_lock = threading.RLock()
_loaded_from: Path | None = None


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _root() -> Path:
    path = data_dir() / "engine"
    path.mkdir(exist_ok=True)
    return path


def _downloaded() -> Path | None:
    dirs = [d for d in _root().iterdir() if d.is_dir() and re.fullmatch(r"[\d.]+", d.name)]
    return max(dirs, key=lambda d: _key(d.name), default=None)


def _shipped_version() -> str:
    if is_frozen():
        source = (bundle_dir() / "engine" / "yt_dlp" / "version.py").read_text("utf-8")
        return re.search(r"__version__ = '([\d.]+)'", source)[1]
    from importlib.metadata import version

    return version("yt-dlp")


def version() -> str:
    newest = _downloaded()
    shipped = _shipped_version()
    return newest.name if newest and _key(newest.name) > _key(shipped) else shipped


def _forget() -> None:
    for name in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
        del sys.modules[name]


def load() -> ModuleType:
    """Import the newest usable yt-dlp."""
    global _loaded_from
    with _lock:
        shipped = bundle_dir() / "engine" if is_frozen() else None
        newest = _downloaded()
        if newest and _key(newest.name) <= _key(_shipped_version()):
            newest = None
        want = newest or shipped
        if "yt_dlp" in sys.modules and _loaded_from == want:
            return sys.modules["yt_dlp"]
        if _loaded_from:
            sys.path[:] = [p for p in sys.path if p != str(_loaded_from)]
        _forget()
        if want:
            sys.path.insert(0, str(want))
        _loaded_from = want
        try:
            import yt_dlp
            import yt_dlp_ejs  # noqa: F401
        except Exception:
            if not newest:
                raise
            sys.path.remove(str(newest))
            shutil.rmtree(newest, ignore_errors=True)
            _loaded_from = None
            return load()
        return yt_dlp


# --- updating ------------------------------------------------------------------------


def ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    try:
        import certifi

        context.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return context


def fetch(url: str, timeout: float = 20) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "VideoToSlide"})
    with urllib.request.urlopen(request, timeout=timeout, context=ssl_context()) as response:
        return response.read()


def _wheel(release: dict) -> zipfile.ZipFile:
    file = next(f for f in release["urls"] if f["filename"].endswith("-none-any.whl"))
    data = fetch(file["url"], timeout=60)
    if hashlib.sha256(data).hexdigest() != file["digests"]["sha256"]:
        raise ValueError("yt-dlp paketi doğrulanamadı")
    return zipfile.ZipFile(io.BytesIO(data))


def update(force: bool = False) -> bool:
    """Fetch a newer yt-dlp if there is one. Returns True when one was installed."""
    with _lock:
        stamp = _root() / "checked"
        if not force and stamp.exists() and time.time() - stamp.stat().st_mtime < CHECK_EVERY:
            return False
        release = json.loads(fetch("https://pypi.org/pypi/yt-dlp/json"))
        latest = release["info"]["version"]
        if _key(latest) <= _key(version()):
            stamp.touch()
            return False

        core = _wheel(release)
        metadata = next(n for n in core.namelist() if n.endswith(".dist-info/METADATA"))
        pin = re.search(r"^Requires-Dist: yt-dlp-ejs==([\d.]+)", core.read(metadata).decode(), re.M)
        solver = f"yt-dlp-ejs/{pin[1]}" if pin else "yt-dlp-ejs"
        ejs = _wheel(json.loads(fetch(f"https://pypi.org/pypi/{solver}/json")))

        staging = Path(tempfile.mkdtemp(dir=_root()))
        try:
            core.extractall(staging)
            ejs.extractall(staging)
            staging.rename(_root() / latest)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        for old in _root().iterdir():
            if old.is_dir() and old.name != latest and old != _loaded_from:
                shutil.rmtree(old, ignore_errors=True)
        stamp.touch()
        return True
