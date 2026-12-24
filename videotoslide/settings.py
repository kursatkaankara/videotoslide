"""User preferences, kept as JSON next to the app's data."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .paths import data_dir, default_output_dir

BROWSERS = ("", "safari", "chrome", "firefox", "edge", "brave")
HEIGHTS = (720, 1080, 1440, 2160)


@dataclass
class Settings:
    output_dir: str = ""
    max_height: int = 1080
    keep_builds: bool = False
    sensitivity: int = 1
    searchable: bool = True
    hide_speaker: bool = False
    cookies: str = ""

    def __post_init__(self) -> None:
        self.output_dir = self.output_dir or str(default_output_dir())

    def change(self, values: dict) -> None:
        allowed = {
            "max_height": HEIGHTS,
            "sensitivity": (0, 1, 2),
            "cookies": BROWSERS,
            "keep_builds": (True, False),
            "searchable": (True, False),
            "hide_speaker": (True, False),
        }
        for name, value in values.items():
            if name == "output_dir" and Path(str(value)).is_dir():
                self.output_dir = str(value)
            elif name in allowed and value in allowed[name]:
                setattr(self, name, type(getattr(self, name))(value))
        self.save()

    def save(self) -> None:
        _file().write_text(json.dumps(asdict(self), indent=2), "utf-8")

    @classmethod
    def load(cls) -> Settings:
        settings = cls()
        try:
            stored = json.loads(_file().read_text("utf-8"))
            names = {f.name for f in fields(cls)}
            settings.change({k: v for k, v in stored.items() if k in names})
        except (OSError, ValueError, AttributeError):
            pass
        return settings


def _file() -> Path:
    return data_dir() / "settings.json"
