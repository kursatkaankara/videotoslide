"""Where bundled tools and the app's own files live."""

from __future__ import annotations

import functools
import shutil
import sys
from pathlib import Path

APP_NAME = "VideoToSlide"
PACKAGE_DIR = Path(__file__).resolve().parent


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Root of the unpacked PyInstaller bundle (only meaningful when frozen)."""
    return Path(getattr(sys, "_MEIPASS", PACKAGE_DIR.parent))


def asset(name: str) -> Path:
    return PACKAGE_DIR / "assets" / name


def ui_dir() -> Path:
    return PACKAGE_DIR / "ui"


@functools.cache
def ffmpeg_path() -> str:
    if is_frozen():
        return str(bundle_dir() / "bin" / "ffmpeg")
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return shutil.which("ffmpeg") or "ffmpeg"


@functools.cache
def deno_path() -> str | None:
    if is_frozen():
        return str(bundle_dir() / "bin" / "deno")
    try:
        import deno

        return str(deno.find_deno_bin())
    except (ImportError, FileNotFoundError):
        return shutil.which("deno")


def _library(kind: str, fallback: str) -> Path:
    base = Path.home() / "Library" / kind if sys.platform == "darwin" else Path.home() / fallback
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    return _library("Application Support", ".local/share")


def cache_dir() -> Path:
    return _library("Caches", ".cache")


def default_output_dir() -> Path:
    downloads = Path.home() / "Downloads"
    return downloads if downloads.is_dir() else Path.home()
