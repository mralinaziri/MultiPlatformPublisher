"""Extract the static ffmpeg binary from the imageio-ffmpeg wheel.

One-off developer helper: it copies the bundled ``ffmpeg.exe`` into
``tools/ffmpeg/bin/`` (a gitignored folder, same convention as tools/xray), so
the engine and yt-dlp find a real ffmpeg without a system-wide install.
"""

from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(wheel: Path) -> int:
    if not wheel.is_file():
        print(f"wheel not found: {wheel}")
        return 1
    target = ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".exe")]
        if not names:
            print("no .exe inside the wheel")
            return 1
        with archive.open(names[0]) as source, target.open("wb") as destination:
            shutil.copyfileobj(source, destination)
    print(f"wrote {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
