"""Builds small fake lecture videos with a known list of slides."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from videotoslide.paths import asset, ffmpeg_path

W, H, FPS = 1280, 720, 10

TOPICS = [
    ("Giriş ve Ders Planı", ["Dersin amacı ve kapsamı", "Değerlendirme ölçütleri", "Önerilen kaynaklar", "Haftalık çalışma düzeni"]),
    ("Türev Nedir?", ["Anlık değişim oranı", "Teğet doğrusunun eğimi", "f'(x) = lim (f(x+h) - f(x)) / h", "Süreklilik şartı"]),
    ("Zincir Kuralı", ["Bileşke fonksiyonlar", "(f o g)' = f'(g) · g'", "Örnek: sin(x²)", "Sık yapılan hatalar"]),
    ("İntegral Kavramı", ["Alan yorumu", "Riemann toplamları", "Belirli ve belirsiz integral", "Temel teorem"]),
    ("Olasılık Dağılımları", ["Ayrık ve sürekli değişkenler", "Beklenen değer", "Varyans ve standart sapma", "Normal dağılım"]),
    ("Özet ve Ödev", ["Bölüm sonu soruları 1-12", "Teslim tarihi: Cuma", "Ofis saatleri: Salı 14.00", "Gelecek hafta: Matrisler"]),
]  # fmt: skip


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(asset("DejaVuSans.ttf")), size)


def slide(topic: int, bullets: int = 4, *, figure: bool = False, size=(W, H)) -> np.ndarray:
    """One slide with a shared template: header band, footer and page number."""
    title, lines = TOPICS[topic]
    img = Image.new("RGB", (W, H), (250, 250, 247))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 96), fill=(28, 62, 110))
    d.text((48, 24), title, font=font(42), fill="white")
    for i, line in enumerate(lines[:bullets]):
        d.ellipse((70, 178 + i * 92, 84, 192 + i * 92), fill=(200, 80, 40))
        d.text((108, 164 + i * 92), line, font=font(32), fill=(30, 30, 30))
    if figure:
        d.line((800, 560, 1180, 560), fill="black", width=3)
        d.line((800, 560, 800, 200), fill="black", width=3)
        xs = np.arange(0, 360, 4)
        d.line([(800 + x, 550 - 300 * np.exp(-(((x - 180) / (50 + 12 * topic)) ** 2))) for x in xs], fill=(180, 30, 30), width=4)
    d.text((48, 672), "MAT101 - Kalkülüs", font=font(18), fill=(120, 120, 120))
    d.text((1190, 672), str(topic + 1), font=font(18), fill=(120, 120, 120))
    return cv2.resize(cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR), size, interpolation=cv2.INTER_AREA)


_rng = np.random.default_rng(7)
_WALL = cv2.GaussianBlur(_rng.integers(90, 170, (H, W, 3), np.uint8), (0, 0), 60)
_WALL = cv2.addWeighted(_WALL, 1, np.tile(np.linspace(0, 60, W, dtype=np.uint8)[None, :, None], (H, 1, 3)), 1, 0)
_WALL = cv2.resize(_WALL, (W // 2, H // 2), interpolation=cv2.INTER_AREA)


def speaker(t: float, size=(W, H)) -> np.ndarray:
    """A full frame of a person-like shape swaying in front of a wall."""
    img = _WALL.copy()
    w, h = W // 2, H // 2
    cx = int(w / 2 + 35 * np.sin(t * 0.9) + 45 * np.sin(t * 0.13))
    cy = int(165 + 7 * np.sin(t * 2.1))
    cv2.ellipse(img, (cx, 380), (150, 150), 0, 0, 360, (70, 50, 40), -1)
    cv2.ellipse(img, (cx, cy), (52, 70), 0, 0, 360, (140, 170, 215), -1)
    cv2.ellipse(img, (cx, cy + 35), (17, int(3 + 7 * abs(np.sin(t * 7)))), 0, 0, 360, (60, 50, 120), -1)
    for dx in (-20, 20):
        cv2.circle(img, (cx + dx, cy - 10), 5, (30, 30, 30), -1)
    hand = (int(cx + 165 * np.sin(t * 1.7)), int(300 + 35 * np.sin(t * 2.9)))
    cv2.circle(img, hand, 24, (140, 170, 215), -1)
    noise = np.random.default_rng(int(t * 100)).integers(-5, 6, (h, w, 3), np.int16)
    return cv2.resize(np.clip(img + noise, 0, 255).astype(np.uint8), size, interpolation=cv2.INTER_LINEAR)


@dataclass
class Scene:
    seconds: float
    image: np.ndarray | None  # None: the speaker fills the frame
    fade: float = 0.0


@dataclass
class Lecture:
    scenes: list[Scene]
    layout: str = "full"  # full | overlay | side
    cursor: bool = False
    expected: list[np.ndarray] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return sum(s.seconds for s in self.scenes)

    def compose(self, content: np.ndarray, t: float) -> np.ndarray:
        if self.layout == "overlay":
            out = content.copy()
            out[H - 200 : H - 20, W - 340 : W - 20] = speaker(t, (320, 180))
        elif self.layout == "side":
            out = np.full((H, W, 3), (60, 40, 30), np.uint8)
            out[96:624, 20:959] = cv2.resize(content, (939, 528), interpolation=cv2.INTER_AREA)
            out[200:520, 979:1260] = cv2.resize(speaker(t)[:, 324:956], (281, 320), interpolation=cv2.INTER_AREA)
        else:
            out = content.copy()
        if self.cursor:
            x, y = int(640 + 420 * np.sin(t * 0.7)), int(360 + 220 * np.sin(t * 1.1))
            cv2.fillPoly(out, [np.array([(x, y), (x, y + 22), (x + 6, y + 16), (x + 15, y + 15)])], (0, 0, 0))
        return out

    def write(self, path: Path, crf: int = 30) -> Path:
        cmd = [
            ffmpeg_path(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
            "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
            "-g", "50", "-pix_fmt", "yuv420p", str(path),
        ]  # fmt: skip
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        t, prev = 0.0, None
        for scene in self.scenes:
            for i in range(round(scene.seconds * FPS)):
                if scene.image is None:
                    frame = speaker(t)
                else:
                    content = scene.image
                    if prev is not None and i < scene.fade * FPS:
                        k = (i + 1) / (scene.fade * FPS + 1)
                        content = cv2.addWeighted(prev, 1 - k, scene.image, k, 0)
                    frame = self.compose(content, t)
                proc.stdin.write(frame.tobytes())
                t += 1 / FPS
            prev = scene.image
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("ffmpeg failed")
        return path


def standard_lecture(layout: str = "full", cursor: bool = False) -> Lecture:
    """Builds, a fade, a speaker interlude, a revisited slide; six real slides."""
    s = [
        Scene(8, slide(0)),
        Scene(3, slide(1, 1)), Scene(4, slide(1, 2)), Scene(3, slide(1, 3)), Scene(7, slide(1, 4, figure=True)),
        Scene(9, None),
        Scene(7, slide(2), fade=1.0),
        Scene(5, slide(1, 4, figure=True)),
        Scene(3, slide(3, 2)), Scene(6, slide(3, 4, figure=True)),
        Scene(4, slide(4), fade=0.6),
        Scene(8, slide(5)),
    ]  # fmt: skip
    expected = [slide(0), slide(1, figure=True), slide(2), slide(3, figure=True), slide(4), slide(5)]
    return Lecture(s, layout, cursor, expected)
