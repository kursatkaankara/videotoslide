"""Looks up and downloads videos."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import engine
from .paths import deno_path, ffmpeg_path
from .video import Cancelled

MAX_PLAYLIST = 200


class DownloadFailed(Exception):
    """Carries a message for the user; `retry` means a newer yt-dlp may help."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


@dataclass
class Progress:
    fraction: float | None
    speed: float | None  # bytes per second


def parse_links(text: str) -> list[str]:
    """Links in the pasted text, in order, without repeats."""
    pattern = r"https?://[^\s<>\"']+|(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/[^\s<>\"']+"
    links = []
    for link in re.findall(pattern, text):
        link = link.rstrip(".,;)")
        if not link.startswith("http"):
            link = "https://" + link
        if link not in links:
            links.append(link)
    return links


def slide_links(description: str) -> list[str]:
    """Links in a video description that probably lead to the original slides."""
    found = []
    for line in (description or "").splitlines():
        hinted = re.search(r"sla[yi]t|slide|sunum|sunu\b|ders not|lecture note|powerpoint|\bppt|\bpdf", line, re.I)
        for url in re.findall(r"https?://[^\s<>\"')]+", line):
            url = url.rstrip(".,;")
            document = re.search(
                r"\.(pdf|pptx?|key|odp)(\?|$)|docs\.google\.com/presentation|slideshare\.net|speakerdeck\.com", url, re.I
            )
            if (document or (hinted and not re.search(r"youtu\.?be", url))) and url not in found:
                found.append(url)
    return found


def _params(cookies: str) -> dict:
    params = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "color": "never",
        "noplaylist": True,
        "extract_flat": "in_playlist",
        "ffmpeg_location": ffmpeg_path(),
        "retries": 10,
        "fragment_retries": 10,
        "socket_timeout": 30,
        "cachedir": False,
    }
    if deno := deno_path():
        params["js_runtimes"] = {"deno": {"path": deno}}
    if cookies:
        params["cookiesfrombrowser"] = (cookies,)
    return params


def lookup(url: str, cookies: str = "") -> dict:
    """Metadata of a video, or a playlist with flat `entries`."""
    ytdl = engine.load()
    try:
        with ytdl.YoutubeDL(_params(cookies)) as ydl:
            info = ydl.extract_info(url, download=False)
            info = ydl.sanitize_info(info)
    except Exception as e:
        raise _explain(e) from e
    if info.get("_type") == "playlist":
        info["entries"] = [e for e in info.get("entries") or [] if e and e.get("url")]
        if not info["entries"]:
            raise DownloadFailed("Bu listede video bulunamadı.")
        if len(info["entries"]) > MAX_PLAYLIST:
            raise DownloadFailed(
                f"Bu listede {len(info['entries'])} video var. En fazla {MAX_PLAYLIST} videoluk listeler eklenebilir."
            )
    elif info.get("is_live"):
        raise DownloadFailed("Bu bir canlı yayın. Yayın bitip video olarak yüklenince yeniden dene.")
    return info


def stream_choice(max_height: int) -> dict:
    """Picture only, and VP9 if possible: it keeps slide text sharp in fewer bytes.

    AV1 comes last because the bundled ffmpeg decodes it slowly.
    """
    return {"format": "bv*/b", "format_sort": [f"res:{max_height}", "vcodec:vp9"]}


def download(
    url: str,
    folder: Path,
    max_height: int,
    cookies: str = "",
    progress: Callable[[Progress], None] = lambda _: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Download only the picture (no sound) at up to `max_height` lines."""
    ytdl = engine.load()

    def hook(d: dict) -> None:
        if cancelled():
            raise ytdl.utils.DownloadCancelled
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            progress(Progress(min(1.0, done / total) if total else None, d.get("speed")))

    params = _params(cookies) | {
        **stream_choice(max_height),
        "outtmpl": str(folder / "video.%(ext)s"),
        "progress_hooks": [hook],
        "concurrent_fragment_downloads": 4,
    }
    try:
        with ytdl.YoutubeDL(params) as ydl:
            info = ydl.extract_info(url, download=True)
    except ytdl.utils.DownloadCancelled:
        raise Cancelled from None
    except Exception as e:
        raise _explain(e) from e
    return Path(info["requested_downloads"][0]["filepath"])


def _explain(error: Exception) -> DownloadFailed:
    text = re.sub(r"\x1b\[[\d;]*m", "", str(error))
    cookies = "Ayarlar'dan YouTube'a giriş yaptığın tarayıcıyı seçip yeniden dene."
    rules = [
        (r"not a bot|HTTP Error 429", f"YouTube bu bağlantıdan doğrulama istiyor. {cookies}", False),
        (r"private video|members.only|join this channel", f"Bu video herkese açık değil. {cookies}", False),
        (r"confirm your age|age.restricted", f"Bu video yaş sınırlı. {cookies}", False),
        (r"could not (find|copy).*cookies|cookies? database|keyring|decrypt|Operation not permitted",
         "Tarayıcı çerezleri okunamadı. Ayarlar'dan başka bir tarayıcı seç ya da çerez kullanımını kapat.", False),
        (r"not available in your country|geo.?restrict", "Bu video bulunduğun ülkede izlenemiyor.", False),
        (r"premieres in|will begin in|live event", "Bu video henüz yayınlanmadı.", False),
        (r"video unavailable|has been removed|account.*terminated|HTTP Error 404", "Video bulunamadı ya da kaldırılmış.", False),
        (r"unsupported url|is not a valid url", "Bu bağlantıda video bulunamadı.", False),
        (r"getaddrinfo|nodename nor servname|timed out|network is unreachable|connection (refused|reset)|Failed to resolve",
         "İnternet bağlantısı kurulamadı. Bağlantını kontrol edip yeniden dene.", False),
        (r"no space left", "Diskte yer kalmadı.", False),
    ]  # fmt: skip
    for pattern, message, retry in rules:
        if re.search(pattern, text, re.I):
            return DownloadFailed(message, retry)
    detail = re.sub(r"^ERROR:\s*", "", text).split("; please report")[0].strip()[:300]
    return DownloadFailed(f"Video indirilemedi: {detail}", retry=True)
