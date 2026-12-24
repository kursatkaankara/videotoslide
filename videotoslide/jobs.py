"""The queue: every video goes from link to PDF here."""

from __future__ import annotations

import itertools
import logging
import queue
import re
import shutil
import tempfile
import threading
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import engine, pdf, speaker, youtube
from .detector import Options, detect, median_image
from .paths import cache_dir
from .settings import Settings
from .video import Cancelled, VideoError, VideoInfo, grab_frame, probe

log = logging.getLogger(__name__)
RUNNING = ("preparing", "downloading", "analyzing", "extracting", "saving")


class UserError(Exception):
    """A message to show to the user as it is."""


@dataclass
class SlideItem:
    id: int
    time: float
    is_slide: bool
    selected: bool
    manual: bool = False
    speakers: list[speaker.Box] = field(default_factory=list)  # windows that show the lecturer


@dataclass(eq=False)
class Job:
    id: int
    title: str
    url: str = ""
    path: str = ""  # a local file, or the download once it is there
    video_id: str = ""
    status: str = "queued"
    progress: float | None = None
    speed: float | None = None
    error: str = ""
    slides: list[SlideItem] = field(default_factory=list)
    crop: pdf.Quad | None = None
    pdf_path: str = ""
    dirty: bool = False  # the choice of slides changed after the PDF was saved
    slide_links: list[str] = field(default_factory=list)
    duration: float = 0.0
    folder: Path | None = None
    info: VideoInfo | None = None
    known_text: dict = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: threading.RLock = field(default_factory=threading.RLock)
    slide_ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def summary(self) -> dict:
        names = (
            "id", "title", "url", "video_id", "status", "progress", "speed", "error", "crop",
            "pdf_path", "dirty", "slide_links", "duration",
        )  # fmt: skip
        out = {n: getattr(self, n) for n in names}
        out["selected"] = sum(s.selected for s in self.slides)
        out["cancelling"] = self.cancel.is_set() and self.status in RUNNING
        return out

    def slide_file(self, slide_id: int) -> Path:
        return self.folder / f"slide{slide_id}.png"

    def slide(self, slide_id: int) -> SlideItem:
        found = next((s for s in self.slides if s.id == slide_id), None)
        if not found:
            raise UserError("Slayt bulunamadı.")
        return found


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def parse_clock(text: str) -> float:
    if not re.fullmatch(r"\s*\d+(:\d{1,2}){0,2}([.,]\d+)?\s*", text):
        raise UserError("Zamanı 12:34 ya da 1:02:03 biçiminde yaz.")
    total = 0.0
    for part in text.replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def safe_name(title: str) -> str:
    """A file name that Finder, Windows and cloud drives all accept."""
    name = unicodedata.normalize("NFC", title)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    while len(name.encode("utf-8")) > 180:
        name = name[:-1].rstrip()
    return name or "Slaytlar"


class Manager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.jobs: list[Job] = []
        self._ids = itertools.count(1)
        self._queue: queue.Queue[Job] = queue.Queue()
        self._work = cache_dir() / "work"
        # Left over when the app was force-quit; nothing in it is still in use.
        shutil.rmtree(self._work, ignore_errors=True)
        self._work.mkdir(parents=True, exist_ok=True)
        threading.Thread(target=self._run, daemon=True).start()

    # --- adding and finding ---

    def get(self, job_id: int) -> Job:
        job = next((j for j in self.jobs if j.id == job_id), None)
        if not job:
            raise UserError("Video listede yok.")
        return job

    def add_links(self, text: str) -> list[Job]:
        links = youtube.parse_links(text)
        if not links:
            raise UserError("Geçerli bir video bağlantısı bulunamadı.")
        waiting = {j.url for j in self.jobs if j.status not in ("error", "cancelled")}
        fresh = [link for link in links if link not in waiting]
        if not fresh:
            raise UserError("Bu video zaten listede.")
        return [self._add(Job(next(self._ids), link, url=link)) for link in fresh]

    def add_file(self, path: str) -> Job:
        return self._add(Job(next(self._ids), Path(path).stem, path=path))

    def _add(self, job: Job, at: int | None = None) -> Job:
        job.folder = Path(tempfile.mkdtemp(prefix=f"{job.id}-", dir=self._work))
        self.jobs.insert(len(self.jobs) if at is None else at, job)
        self._queue.put(job)
        return job

    # --- actions from the window ---

    def change_settings(self, values: dict) -> None:
        before = self.settings.hide_speaker
        self.settings.change(values)
        if self.settings.hide_speaker == before:
            return
        for job in self.jobs:
            with job.lock:
                if any(s.selected and s.speakers for s in job.slides):
                    job.dirty = True

    def cancel(self, job: Job) -> None:
        job.cancel.set()
        if job.status == "queued":
            job.status = "cancelled"

    def remove(self, job: Job) -> None:
        self.cancel(job)
        self.jobs.remove(job)
        if job.status not in RUNNING:
            shutil.rmtree(job.folder, ignore_errors=True)

    def retry(self, job: Job) -> None:
        with job.lock:
            if job.status in RUNNING or job.status == "queued":
                return
            job.cancel.clear()
            job.status, job.error, job.progress = "queued", "", None
        self._queue.put(job)

    def select(self, job: Job, choice: dict[str, bool]) -> None:
        with job.lock:
            for slide_id, on in choice.items():
                job.slide(int(slide_id)).selected = bool(on)
            job.dirty = True

    def set_crop(self, job: Job, quad: pdf.Quad | None) -> None:
        if quad is not None:
            points = np.array(quad, float)
            if points.shape != (4, 2) or not np.isfinite(points).all():
                raise UserError("Kırpma alanı geçersiz.")
            points = points.clip(0, 1)
            if not cv2.isContourConvex(points.astype(np.float32)) or cv2.contourArea(points.astype(np.float32)) < 0.01:
                raise UserError("Kırpma alanı çok küçük ya da köşeleri çapraz.")
            quad = points.tolist()
        with job.lock:
            job.crop, job.dirty = quad, True

    def add_frame(self, job: Job, time: str) -> SlideItem:
        seconds = parse_clock(time)
        if not job.info or seconds > job.info.duration:
            raise UserError("Bu zaman videonun süresini aşıyor.")
        image = grab_frame(job.path, min(seconds, job.info.duration - 0.2), job.info)
        if image is None:
            raise UserError("Bu andaki kare okunamadı.")
        with job.lock:
            before = [s for s in job.slides if s.is_slide and not s.manual and s.time <= seconds]
            speakers = before[-1].speakers if before else []
            item = SlideItem(next(job.slide_ids), seconds, True, True, manual=True, speakers=speakers)
            _save(job.slide_file(item.id), image)
            job.slides = sorted([*job.slides, item], key=lambda s: s.time)
            job.dirty = True
        return item

    def save_again(self, job: Job) -> None:
        """Write the PDF again in the background, after the user's changes."""
        with job.lock:
            if job.status in RUNNING or job.status == "queued" or not job.slides:
                return
            if not any(s.selected for s in job.slides):
                raise UserError("PDF için en az bir slayt seç.")
            job.cancel.clear()
            job.status, job.progress, job.error = "saving", 0.0, ""
        threading.Thread(target=self._guard, args=(job, self._save_pdf), daemon=True).start()

    def picture(self, job: Job, slide_id: int, kind: str, covered: bool = False) -> bytes:
        item = job.slide(slide_id)
        image = cv2.imread(str(job.slide_file(item.id)))
        if image is None:
            raise UserError("Slayt görüntüsü bulunamadı.")
        if covered:
            image = speaker.cover(image, item.speakers)
        if kind != "raw":
            image = pdf.crop(image, job.crop)
        if kind == "thumb" and image.shape[1] > 560:
            size = (560, max(1, round(560 * image.shape[0] / image.shape[1])))
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        return pdf.to_jpeg(image, 88)

    def busy(self) -> bool:
        return any(j.status in RUNNING or j.status == "queued" for j in self.jobs)

    def close(self) -> None:
        for job in self.jobs:
            job.cancel.set()
        shutil.rmtree(self._work, ignore_errors=True)

    # --- the work itself ---

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job.status == "queued" and job in self.jobs:
                self._guard(job, self._process)

    def _guard(self, job: Job, work: Callable[[Job], None]) -> None:
        try:
            work(job)
        except Cancelled:
            # Stopping while saving keeps the slides that were already found.
            job.status = "done" if job.slides else "cancelled"
        except VideoError as e:
            job.status, job.error = "error", str(e)
            if job.url:
                job.path = ""  # a broken download; fetch it again on retry
        except (UserError, youtube.DownloadFailed) as e:
            job.status, job.error = "error", str(e)
        except PermissionError:
            job.status = "error"
            job.error = f"“{self.settings.output_dir}” klasörüne yazılamadı. Ayarlar'dan başka bir klasör seç."
        except OSError as e:
            log.exception("job failed")
            job.status, job.error = "error", f"Dosya işlemi başarısız oldu: {e.strerror or e}"
        except Exception as e:
            log.exception("job failed")
            job.status, job.error = "error", f"Beklenmeyen bir hata oluştu: {e}"
        finally:
            job.speed = None
            if job not in self.jobs:
                shutil.rmtree(job.folder, ignore_errors=True)

    def _process(self, job: Job) -> None:
        if not job.path:
            self._fetch(job)
        if job not in self.jobs:
            return  # it was a playlist and made room for its videos
        self._find_slides(job)
        if not any(s.selected for s in job.slides):
            job.status = "done"
            return
        self._save_pdf(job)

    def _fetch(self, job: Job) -> None:
        job.status, job.progress = "preparing", None
        cookies = self.settings.cookies
        try:
            info = youtube.lookup(job.url, cookies)
        except youtube.DownloadFailed as e:
            if not e.retry or not self._newer_engine():
                raise
            info = youtube.lookup(job.url, cookies)
        if job.cancel.is_set():
            raise Cancelled
        if info.get("_type") == "playlist":
            self._expand(job, info["entries"])
            return
        job.title = info.get("title") or job.title
        job.video_id = info["id"] if info.get("extractor_key") == "Youtube" else ""
        job.slide_links = youtube.slide_links(info.get("description") or "")

        def on_progress(p: youtube.Progress) -> None:
            job.progress, job.speed = p.fraction, p.speed

        def get() -> Path:
            job.status, job.progress = "downloading", 0.0
            return youtube.download(
                job.url, job.folder, self.settings.max_height, cookies, on_progress, job.cancel.is_set
            )

        try:
            job.path = str(get())
        except youtube.DownloadFailed as e:
            if not e.retry or not self._newer_engine():
                raise
            job.path = str(get())

    def _expand(self, job: Job, entries: list[dict]) -> None:
        with job.lock:
            if job not in self.jobs:
                return
            at = self.jobs.index(job)
            self.jobs.remove(job)
        known = {j.url for j in self.jobs}
        fresh = [e for e in entries if e["url"] not in known]
        for n, entry in enumerate(fresh):
            self._add(Job(next(self._ids), entry.get("title") or entry["url"], url=entry["url"]), at + n)

    @staticmethod
    def _newer_engine() -> bool:
        try:
            return engine.update(force=True)
        except Exception:
            log.exception("engine update failed")
            return False

    def _find_slides(self, job: Job) -> None:
        job.status, job.progress, job.speed = "analyzing", 0.0, None
        job.info = probe(job.path)
        job.duration = job.info.duration

        def on_progress(p: float) -> None:
            job.progress = p

        options = Options(self.settings.keep_builds, self.settings.sensitivity)
        found = detect(job.path, job.info, options, on_progress, job.cancel.is_set)

        job.status, job.progress = "extracting", 0.0
        items, done = [], itertools.count(1)

        def extract(slide):
            if job.cancel.is_set():
                raise Cancelled
            frames = [grab_frame(job.path, t, job.info) for t in slide.picks]
            frames = [f for f in frames if f is not None]
            if not frames:
                return None
            item = SlideItem(
                next(job.slide_ids), slide.start, slide.is_slide, slide.is_slide, speakers=slide.speakers
            )
            image = median_image(frames)
            _save(job.slide_file(item.id), image)
            job.progress = next(done) / len(found)
            small = (480, round(480 * job.info.height / job.info.width))
            return item, cv2.resize(image, small, interpolation=cv2.INTER_AREA)

        workers = 4 if job.info.height <= 1080 else 2
        with ThreadPoolExecutor(workers) as pool:
            items = [r for r in pool.map(extract, found) if r]
        with job.lock:
            for old in job.slides:
                job.slide_file(old.id).unlink(missing_ok=True)
            job.slides = sorted((i for i, _ in items), key=lambda s: s.time)
            job.crop = job.crop or pdf.black_bars([image for i, image in items if i.is_slide])

    def _save_pdf(self, job: Job) -> None:
        job.status, job.progress = "saving", 0.0
        with job.lock:
            chosen = [s for s in job.slides if s.selected]
            quad = job.crop
            covered = self.settings.hide_speaker
            job.dirty = False
        target = self._target(job)

        def pages():
            for n, item in enumerate(chosen):
                if job.cancel.is_set():
                    raise Cancelled
                job.progress = n / len(chosen)
                image = cv2.imread(str(job.slide_file(item.id)))
                if covered:
                    image = speaker.cover(image, item.speakers)
                yield f"{n + 1}. slayt · {clock(item.time)}", pdf.crop(image, quad)

        try:
            pdf.write_pdf(target, job.title, pages(), self.settings.searchable, job.known_text)
        except BaseException:
            job.dirty = True
            raise
        job.pdf_path = str(target)
        job.status, job.progress = "done", None

    def _target(self, job: Job) -> Path:
        """The job's own PDF, or a name that does not overwrite anything."""
        folder = Path(self.settings.output_dir)
        if job.pdf_path and Path(job.pdf_path).parent == folder:
            return Path(job.pdf_path)
        folder.mkdir(parents=True, exist_ok=True)
        name = safe_name(job.title)
        for n in itertools.count(1):
            path = folder / (f"{name}.pdf" if n == 1 else f"{name} ({n}).pdf")
            if not path.exists():
                return path


def _save(path: Path, image: np.ndarray) -> None:
    if not cv2.imwrite(str(path), image, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
        raise OSError("görüntü kaydedilemedi")
