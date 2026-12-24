#!/bin/bash
# Builds and checks dist/VideoToSlide.app, then packs it into a disk image.
# Usage: VERSION=1.0.7 packaging/build.sh
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${VERSION:-0.0.0}"
MIN_MACOS=13.0
APP=dist/VideoToSlide.app
case "$(uname -m)" in arm64) NAME=AppleSilicon ;; *) NAME=Intel ;; esac

rm -rf build dist
mkdir -p build/tools
python - <<'PY'
import shutil, deno, imageio_ffmpeg
shutil.copy(imageio_ffmpeg.get_ffmpeg_exe(), "build/tools/ffmpeg")
shutil.copy(deno.find_deno_bin(), "build/tools/deno")
PY
chmod +x build/tools/*

VERSION="$VERSION" python -m PyInstaller --noconfirm --log-level WARN packaging/VideoToSlide.spec

echo "== every binary must run on macOS $MIN_MACOS"
too_new=0
while IFS= read -r file; do
  # vtool fails on files that are not Mach-O, such as scripts; those have no limit.
  minos=$({ vtool -show-build "$file" 2>/dev/null || true; } | awk '
    $1 == "cmd" {old = ($2 ~ /VERSION_MIN/)}
    $1 == "minos" || (old && $1 == "version") {print $2}' | sort -V | tail -1)
  if [ -n "$minos" ] && [ "$(printf '%s\n' "$minos" "$MIN_MACOS" | sort -V | tail -1)" != "$MIN_MACOS" ]; then
    echo "$file needs macOS $minos"
    too_new=1
  fi
done < <(find "$APP" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \))
[ "$too_new" = 0 ]

echo "== signature"
codesign --verify --deep --strict "$APP"

echo "== disk image"
mkdir -p build/dmg
cp -R "$APP" build/dmg/
ln -s /Applications build/dmg/Applications
for attempt in 1 2 3; do # hdiutil is sometimes briefly "busy" on build machines
  hdiutil create -volname VideoToSlide -srcfolder build/dmg -ov -format UDZO "dist/VideoToSlide-$NAME.dmg" && break
  [ "$attempt" = 3 ] && exit 1
  sleep 5
done
ls -lh dist
