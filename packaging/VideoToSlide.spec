# PyInstaller recipe; run through packaging/build.sh
import importlib.util
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
VERSION = os.environ.get("VERSION", "0.0.0")


def package(name):
    return str(Path(importlib.util.find_spec(name).origin).parent)


# yt-dlp stays outside the frozen archive so that the app can swap in a newer one
# (videotoslide/engine.py). PyInstaller cannot see what it imports, now or in a
# later version, so its dependencies and the whole standard library are listed.
skip = {
    "antigravity", "this", "idlelib", "turtle", "turtledemo", "tkinter", "test", "lib2to3",
    "ensurepip", "venv", "msvcrt", "winreg", "winsound", "nt",
}  # fmt: skip
stdlib = [
    module
    for name in sorted(sys.stdlib_module_names - skip)
    if not name.startswith("_") and importlib.util.find_spec(name)
    for module in ([name] if not importlib.util.find_spec(name).submodule_search_locations
                   else collect_submodules(name, filter=lambda m: ".test" not in m and ".idle" not in m))
]  # fmt: skip
engine_needs = [
    module
    for name in ("requests", "urllib3", "websockets", "certifi", "brotli", "mutagen", "Cryptodome")
    for module in collect_submodules(name, filter=lambda m: "SelfTest" not in m)
]

a = Analysis(
    [str(ROOT / "videotoslide" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=[(str(ROOT / "build" / "tools" / tool), "bin") for tool in ("ffmpeg", "deno")],
    datas=[
        (str(ROOT / "videotoslide" / "ui"), "videotoslide/ui"),
        (str(ROOT / "videotoslide" / "assets"), "videotoslide/assets"),
        (package("yt_dlp"), "engine/yt_dlp"),
        (package("yt_dlp_ejs"), "engine/yt_dlp_ejs"),
    ],
    hiddenimports=stdlib + engine_needs + ["Vision"],
    excludes=["yt_dlp", "yt_dlp_ejs", "imageio_ffmpeg", "deno", "tkinter", "PyQt6", "PySide6", "gi", "IPython", "matplotlib"],
)
exe = EXE(
    PYZ(a.pure),
    a.scripts,
    exclude_binaries=True,
    name="VideoToSlide",
    console=False,
    strip=False,
    upx=False,
)
files = COLLECT(exe, a.binaries, a.datas, name="VideoToSlide", strip=False, upx=False)
app = BUNDLE(
    files,
    name="VideoToSlide.app",
    icon=str(ROOT / "packaging" / "icon.icns"),
    bundle_identifier="com.kursatkaankara.videotoslide",
    version=VERSION,
    info_plist={
        "CFBundleDevelopmentRegion": "tr",
        "CFBundleLocalizations": ["tr"],
        "LSMinimumSystemVersion": "13.0",
        "LSApplicationCategoryType": "public.app-category.education",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "NSDownloadsFolderUsageDescription": "PDF dosyaları İndirilenler klasörüne kaydedilir.",
        "NSDocumentsFolderUsageDescription": "PDF dosyaları seçtiğin klasöre kaydedilir.",
        "NSDesktopFolderUsageDescription": "PDF dosyaları seçtiğin klasöre kaydedilir.",
        "NSRemovableVolumesUsageDescription": "PDF dosyaları seçtiğin klasöre kaydedilir.",
    },
)
