"""The macOS window around the local page."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__, engine, ocr, youtube
from .jobs import RUNNING, Manager
from .paths import APP_NAME, data_dir, deno_path
from .server import Api, Native, serve
from .settings import Settings
from .video import probe

VIDEO_FILES = "Video (*.mp4;*.mov;*.m4v;*.mkv;*.webm;*.avi)"
TEXTS = {
    "global.quitConfirmation": "İşlem sürüyor. Çıkarsan işlenmekte olan videolar yarıda kalır.",
    "global.ok": "Tamam",
    "global.quit": "Çık",
    "global.cancel": "Vazgeç",
    "cocoa.menu.about": "Hakkında:",
    "cocoa.menu.services": "Servisler",
    "cocoa.menu.view": "Görüntü",
    "cocoa.menu.edit": "Düzen",
    "cocoa.menu.hide": "Gizle:",
    "cocoa.menu.hideOthers": "Diğerlerini Gizle",
    "cocoa.menu.showAll": "Tümünü Göster",
    "cocoa.menu.quit": "Çık:",
    "cocoa.menu.fullscreen": "Tam Ekrana Geç",
    "cocoa.menu.cut": "Kes",
    "cocoa.menu.copy": "Kopyala",
    "cocoa.menu.paste": "Yapıştır",
    "cocoa.menu.selectAll": "Tümünü Seç",
}


# Measured in the real window: the build machine has nobody to look at it.
LAYOUT = """(() => {
  const box = (s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); };
  const main = document.querySelector("main");
  return {
    window: [innerWidth, innerHeight], side: box("aside"), card: box(".card"), picture: box(".card img"),
    button: getComputedStyle(document.querySelector("#add .primary")).backgroundColor,
    overflows: main.scrollWidth > main.clientWidth || document.body.scrollWidth > innerWidth,
  };
})()"""


def setup_logging() -> None:
    handler = logging.handlers.RotatingFileHandler(
        data_dir() / "log.txt", maxBytes=500_000, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.info("%s %s", APP_NAME, __version__)


def main() -> None:
    setup_logging()
    if "--selftest" in sys.argv:
        sys.exit(selftest(*sys.argv[sys.argv.index("--selftest") + 1 :]))
    manager = Manager(Settings.load())
    run_window(manager)


def run_window(manager: Manager, after_load=None) -> None:
    import webview

    native = Native()
    api = Api(manager, native)
    server, address = serve(api)
    window = webview.create_window(
        APP_NAME, address, width=1180, height=780, min_size=(860, 560), text_select=True
    )

    def pick_folder() -> str | None:
        chosen = window.create_file_dialog(webview.FileDialog.FOLDER, directory=manager.settings.output_dir)
        return chosen[0] if chosen else None

    def pick_videos() -> list[str]:
        chosen = window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True, file_types=(VIDEO_FILES,)
        )
        return list(chosen or ())

    def closing() -> None:
        # Runs on the main thread, where opening a dialog ourselves would lock up;
        # pywebview asks on its own when confirm_close is set.
        window.confirm_close = manager.busy()
        if not window.confirm_close:
            manager.close()

    native.pick_folder, native.pick_videos = pick_folder, pick_videos
    if after_load:
        window.events.loaded += lambda: threading.Thread(target=after_load, args=(window,), daemon=True).start()
    else:
        window.events.closing += closing
        threading.Thread(target=api.check_updates, daemon=True).start()
    try:
        webview.start(localization=TEXTS)
    finally:
        manager.close()
        server.shutdown()


def selftest(video: str, folder: str, url: str = "") -> int:
    """Run the built app end to end without a user; used by the release build."""
    report: dict = {"version": __version__}

    def write_report() -> None:
        (Path(folder) / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), "utf-8")

    def give_up() -> None:
        write_report()
        os._exit(2)

    watchdog = threading.Timer(300, give_up)
    watchdog.daemon = True
    watchdog.start()
    manager = Manager(Settings(output_dir=folder))
    report["engine"] = engine.load().version.__version__
    deno = subprocess.run([deno_path(), "eval", "console.log(6*7)"], capture_output=True, text=True)
    report["deno"] = deno.stdout.strip() or deno.stderr
    report["ocr"] = ocr.available()

    job = manager.add_file(video)
    while job.status == "queued" or job.status in RUNNING:
        time.sleep(0.2)
    report |= {"status": job.status, "error": job.error, "slides": len(job.slides), "pdf": job.pdf_path}
    if url:
        # For information only: YouTube often turns away data centers.
        try:
            info = youtube.lookup(url)
            path = youtube.download(url, Path(folder), 1080)
            report["youtube"] = f"{info['title']}: {path.name}, {probe(str(path))}"
            path.unlink()
        except Exception as e:
            report["youtube"] = f"{type(e).__name__}: {e}"
    write_report()

    def look(window) -> None:
        try:
            deadline = time.time() + 20
            while time.time() < deadline and not report.get("window"):
                report["window"] = window.evaluate_js("document.querySelectorAll('.job').length") or 0
                time.sleep(0.3)
            window.evaluate_js("document.querySelector('.job').click()")
            time.sleep(4)
            report["cards"] = window.evaluate_js(
                "[...document.querySelectorAll('.card img')].filter(i => i.naturalWidth > 0).length"
            )
            report["layout"] = window.evaluate_js(LAYOUT)
            subprocess.run(["screencapture", "-x", str(Path(folder) / "screen.png")], check=False)
        finally:
            window.destroy()

    run_window(manager, look)
    write_report()
    good = (
        report["status"] == "done"
        and report["slides"] > 0
        and report["deno"] == "42"
        and report["ocr"]
        and report.get("window")
        and report.get("cards") == report["slides"]
        and not report["layout"]["overflows"]
    )
    return 0 if good else 1
