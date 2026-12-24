import cv2
import numpy as np
import pytest
from pypdf import PdfReader
from synth import slide

from videotoslide import ocr, pdf


def test_pages_labels_and_size(tmp_path):
    path = tmp_path / "a.pdf"
    pdf.write_pdf(path, "Türev Dersi", [("1. slayt · 0:05", slide(0)), ("2. slayt · 1:10", slide(1))], with_text=False)
    reader = PdfReader(path)
    assert reader.metadata.title == "Türev Dersi"
    assert [o.title for o in reader.outline] == ["1. slayt · 0:05", "2. slayt · 1:10"]
    assert [round(x) for x in reader.pages[0].mediabox[2:]] == [960, 540]
    image = reader.pages[0].images[0]
    assert image.image.size == (1280, 720)
    assert cv2.absdiff(cv2.cvtColor(np.array(image.image), cv2.COLOR_RGB2BGR), slide(0)).mean() < 1.0
    assert path.stat().st_size < 1.05 * sum(len(pdf.to_jpeg(slide(n))) for n in (0, 1)) + 5000
    assert list(tmp_path.iterdir()) == [path]


def test_text_is_searchable_with_turkish_letters(tmp_path, monkeypatch):
    lines = [ocr.Line("Değişim ölçüsü: ığüşöç İĞÜŞÖÇ", 0.1, 0.5, 0.4, 0.05)]
    calls = []
    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "recognize", lambda jpeg: calls.append(1) or lines)
    known = {}
    for _ in range(2):
        pdf.write_pdf(tmp_path / "a.pdf", "x", [("1", slide(0))], True, known)
    assert PdfReader(tmp_path / "a.pdf").pages[0].extract_text().strip() == lines[0].text
    assert len(calls) == 1  # the second export reuses the text


@pytest.mark.skipif(not ocr.available(), reason="needs macOS")
def test_vision_reads_a_slide():
    text = " ".join(line.text for line in ocr.recognize(pdf.to_jpeg(slide(3))))
    assert "Riemann" in text
    assert "ntegral" in text


def test_failed_export_leaves_nothing(tmp_path):
    def pages():
        yield "1", slide(0)
        raise RuntimeError

    with pytest.raises(RuntimeError):
        pdf.write_pdf(tmp_path / "a.pdf", "x", pages(), with_text=False)
    assert not list(tmp_path.iterdir())


def test_crop_rectangle_and_tilted():
    page = slide(1)
    assert pdf.crop(page, None) is page
    cut = pdf.crop(page, [[0.25, 0.5], [0.75, 0.5], [0.75, 1], [0.25, 1]])
    assert np.array_equal(cut, page[360:720, 320:960])

    corners = np.float32([[200, 90], [1080, 40], [1100, 640], [180, 600]])
    move = cv2.getPerspectiveTransform(np.float32([[0, 0], [1280, 0], [1280, 720], [0, 720]]), corners)
    filmed = cv2.warpPerspective(page, move, (1280, 720), flags=cv2.INTER_AREA)
    flat = pdf.crop(filmed, (corners / [1280, 720]).tolist())
    assert cv2.absdiff(cv2.resize(flat, (1280, 720)), page).mean() < 6


def test_black_bars():
    boxed = np.zeros((720, 1280, 3), np.uint8)
    boxed[:, 160:1120] = cv2.resize(slide(1), (960, 720))
    (left, top), _, (right, bottom), _ = pdf.black_bars([boxed, boxed])
    assert (left, right) == pytest.approx((0.125, 0.875), abs=0.005)
    assert (top, bottom) == (0, 1)
    assert pdf.black_bars([slide(1)]) is None
    dark = np.zeros((720, 1280, 3), np.uint8)
    cv2.putText(dark, "Karanlik tema", (100, 200), 0, 3, (255, 255, 255), 6)
    assert pdf.black_bars([dark]) is None  # a black slide is not a bar
