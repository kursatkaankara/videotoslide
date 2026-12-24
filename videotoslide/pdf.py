"""Turns slide pictures into a PDF, with invisible text on top for searching."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np
from reportlab import rl_config
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from . import ocr
from .paths import asset

PAGE_WIDTH = 960.0  # points; the width of a PowerPoint 16:9 slide
FONT = "SlideText"
Quad = list[list[float]]  # corners as shares of the picture: TL, TR, BR, BL


def crop(image: np.ndarray, quad: Quad | None) -> np.ndarray:
    """Cut out the four-cornered area and straighten it."""
    if not quad:
        return image
    h, w = image.shape[:2]
    corners = np.float32([[x * w, y * h] for x, y in quad])
    tl, tr, br, bl = corners
    width = max(16, round(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))))
    height = max(16, round(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))))
    x, y = np.rint(tl).astype(int)
    straight = np.float32([tl, [tl[0] + width, tl[1]], [tl[0] + width, tl[1] + height], [tl[0], tl[1] + height]])
    if np.abs(straight - corners).max() < 1.5:
        return image[y : y + height, x : x + width]
    target = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    return cv2.warpPerspective(
        image, cv2.getPerspectiveTransform(corners, target), (width, height), flags=cv2.INTER_CUBIC
    )


def black_bars(images: list[np.ndarray]) -> Quad | None:
    """The picture area inside letterbox or pillarbox bars, if there are any."""
    if not images:
        return None
    lit = np.max([cv2.resize(i, (320, 180), interpolation=cv2.INTER_AREA).max(axis=2) for i in images], axis=0) > 24
    rows, cols = np.flatnonzero(lit.any(axis=1)), np.flatnonzero(lit.any(axis=0))
    if not len(rows) or not len(cols):
        return None
    left, right = cols[0] / 320, (cols[-1] + 1) / 320
    top, bottom = rows[0] / 180, (rows[-1] + 1) / 180
    h, w = images[0].shape[:2]
    ratio = (right - left) * w / ((bottom - top) * h)
    # Slides with a black background also look like this, so only believe centred
    # bars that leave a usual slide shape.
    centred = abs(left - (1 - right)) < 0.012 and abs(top - (1 - bottom)) < 0.012
    usual = any(abs(ratio / r - 1) < 0.02 for r in (4 / 3, 3 / 2, 16 / 10, 16 / 9))
    trimmed = (right - left) * (bottom - top)
    if not centred or not usual or trimmed > 0.97:
        return None
    return [[left, top], [right, top], [right, bottom], [left, bottom]]


def to_jpeg(image: np.ndarray, quality: int = 92) -> bytes:
    flags = [
        cv2.IMWRITE_JPEG_QUALITY, quality,
        cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444,
        cv2.IMWRITE_JPEG_OPTIMIZE, 1,
    ]  # fmt: skip
    return cv2.imencode(".jpg", image, flags)[1].tobytes()


def write_pdf(
    path: Path,
    title: str,
    pages: Iterable[tuple[str, np.ndarray]],
    with_text: bool = True,
    known_text: dict[bytes, list[ocr.Line]] | None = None,
) -> None:
    """Write (label, picture) pages. The file appears only when complete.

    `known_text` remembers recognized text between exports of the same slides.
    """
    known_text = {} if known_text is None else known_text
    rl_config.useA85 = 0  # keep JPEG data binary: a quarter smaller
    if FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT, str(asset("DejaVuSans.ttf"))))
    with_text = with_text and ocr.available()

    partial = path.with_name(f".{path.stem[:80]}.partial")
    canvas = Canvas(str(partial), pageCompression=1)
    canvas.setTitle(title)
    canvas.setCreator("VideoToSlide")
    try:
        for n, (label, image) in enumerate(pages):
            height = PAGE_WIDTH * image.shape[0] / image.shape[1]
            jpeg = to_jpeg(image)
            canvas.setPageSize((PAGE_WIDTH, height))
            canvas.drawImage(ImageReader(io.BytesIO(jpeg)), 0, 0, PAGE_WIDTH, height)
            canvas.bookmarkPage(f"p{n}")
            canvas.addOutlineEntry(label, f"p{n}")
            if with_text:
                key = hashlib.sha256(jpeg).digest()
                if key not in known_text:
                    known_text[key] = ocr.recognize(jpeg)
                _add_text(canvas, known_text[key], height)
            canvas.showPage()
        canvas.save()
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


def _add_text(canvas: Canvas, lines: list[ocr.Line], page_height: float) -> None:
    for line in lines:
        size = max(1.0, line.height * page_height * 0.8)
        natural = pdfmetrics.stringWidth(line.text, FONT, size)
        if not natural:
            continue
        text = canvas.beginText(line.x * PAGE_WIDTH, line.y * page_height + size * 0.2)
        text.setTextRenderMode(3)  # invisible, but selectable and searchable
        text.setFont(FONT, size)
        text.setHorizScale(100 * line.width * PAGE_WIDTH / natural)
        text.textLine(line.text)
        canvas.drawText(text)
