"""Local HTTP API behind the window.

It listens on 127.0.0.1 only, and every address starts with a random token, so
other programs and web pages cannot talk to it.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, engine, ocr
from .jobs import Manager, UserError
from .paths import ui_dir

log = logging.getLogger(__name__)
RELEASES = "https://github.com/kursatkaankara/videotoslide/releases/latest"
RELEASES_API = "https://api.github.com/repos/kursatkaankara/videotoslide/releases/latest"


@dataclass
class Native:
    """What only the window can do."""

    pick_folder: Callable[[], str | None] = lambda: None
    pick_videos: Callable[[], list[str]] = lambda: []


def open_path(path: str, reveal: bool = False) -> None:
    if not Path(path).exists():
        raise UserError("Dosya bulunamadı. Taşınmış ya da silinmiş olabilir.")
    if sys.platform == "darwin":
        subprocess.run(["open", *(["-R"] if reveal else []), path], check=False)
    else:
        subprocess.run(["xdg-open", str(Path(path).parent) if reveal else path], check=False)


class Api:
    def __init__(self, manager: Manager, native: Native):
        self.manager = manager
        self.native = native
        self.update: dict | None = None

    def check_updates(self) -> None:
        """Runs once in the background when the app starts."""
        try:
            engine.update()
        except Exception as e:
            log.warning("engine update failed: %s", e)
        try:
            latest = json.loads(engine.fetch(RELEASES_API))["tag_name"].lstrip("v")
            if newer(latest, __version__):
                self.update = {"version": latest, "url": RELEASES}
        except Exception as e:
            log.warning("release check failed: %s", e)

    # --- GET ---

    def state(self, open_job: int | None) -> dict:
        jobs = self.manager.jobs[:]
        shown = next((j for j in jobs if j.id == open_job), None)
        return {
            "jobs": [j.summary() for j in jobs],
            "slides": [asdict(s) for s in shown.slides] if shown else [],
            "settings": asdict(self.manager.settings),
            "home": str(Path.home()),
            "ocr": ocr.available(),
            "version": __version__,
            "update": self.update,
        }

    # --- POST ---

    def call(self, name: str, body: dict) -> dict:
        action = getattr(self, f"do_{name}", None)
        if not action:
            raise UserError("Bilinmeyen işlem.")
        return action(body) or {}

    def _job(self, body: dict):
        return self.manager.get(int(body["job"]))

    def do_add(self, body: dict) -> dict:
        return {"ids": [j.id for j in self.manager.add_links(str(body["text"]))]}

    def do_add_files(self, body: dict) -> dict:
        return {"ids": [self.manager.add_file(p).id for p in self.native.pick_videos()]}

    def do_cancel(self, body: dict) -> None:
        self.manager.cancel(self._job(body))

    def do_remove(self, body: dict) -> None:
        self.manager.remove(self._job(body))

    def do_retry(self, body: dict) -> None:
        self.manager.retry(self._job(body))

    def do_select(self, body: dict) -> None:
        self.manager.select(self._job(body), body["choice"])

    def do_crop(self, body: dict) -> None:
        self.manager.set_crop(self._job(body), body["quad"])

    def do_add_frame(self, body: dict) -> dict:
        return asdict(self.manager.add_frame(self._job(body), str(body["time"])))

    def do_save(self, body: dict) -> None:
        self.manager.save_again(self._job(body))

    def do_open(self, body: dict) -> None:
        open_path(self._job(body).pdf_path, bool(body.get("reveal")))

    def do_settings(self, body: dict) -> None:
        self.manager.change_settings(body)

    def do_pick_folder(self, body: dict) -> None:
        if folder := self.native.pick_folder():
            self.manager.settings.change({"output_dir": folder})


def newer(latest: str, current: str) -> bool:
    """Development builds (0.0.0-dev) are never told to update."""
    numbers = [re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v) for v in (latest, current)]
    if not all(numbers):
        return False
    a, b = ([int(x) for x in m.groups()] for m in numbers)
    return a > b


def serve(api: Api) -> tuple[ThreadingHTTPServer, str]:
    """Start serving in the background; returns the server and the page address."""
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:
            pass

        def _send(self, code: int, data: bytes, kind: str, cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, data: dict, code: int = 200) -> None:
            self._send(code, json.dumps(data).encode(), "application/json")

        def _route(self) -> str | None:
            path = self.path.split("?")[0]
            prefix = f"/{token}/"
            return path[len(prefix) :] if path.startswith(prefix) else None

        def _answer(self, work: Callable[[str], None]) -> None:
            route = self._route()
            if route is None:
                self._send(404, b"", "text/plain")
                return
            try:
                work(route)
            except UserError as e:
                self._json({"error": str(e)}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                log.exception("request failed: %s", route)
                self._json({"error": f"Beklenmeyen bir hata oluştu: {e}"}, 500)

        def do_GET(self) -> None:
            self._answer(self._get)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(size)
            self._answer(lambda route: self._json(api.call(route, json.loads(body or b"{}"))))

        def _get(self, route: str) -> None:
            if m := re.fullmatch(r"state/(\d*)", route):
                self._json(api.state(int(m[1]) if m[1] else None))
            elif m := re.fullmatch(r"picture/(\d+)/(\d+)/(thumb|full|raw)(/covered)?", route):
                data = api.manager.picture(api.manager.get(int(m[1])), int(m[2]), m[3], bool(m[4]))
                # The page adds ?v=<crop> to the address, so a picture never changes.
                self._send(200, data, "image/jpeg", "private, max-age=86400")
            else:
                name = route or "index.html"
                file = ui_dir() / name
                if "/" in name or not file.is_file():
                    self._send(404, b"", "text/plain")
                    return
                self._send(200, file.read_bytes(), mimetypes.guess_type(name)[0] or "application/octet-stream")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/{token}/"
