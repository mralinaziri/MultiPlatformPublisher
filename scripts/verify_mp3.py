"""Real-network check: the downloader must return a real MP3 for /mp3."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mpp.config import load_config  # noqa: E402
from mpp.downloader import MediaDownloader, find_ffmpeg  # noqa: E402

URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def head(path: Path) -> str:
    raw = path.read_bytes()[:10]
    if raw[:3] == b"ID3":
        return "ID3 tag (real MP3)"
    if raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "MPEG frame sync (real MP3)"
    return f"NOT MP3: {raw.hex()}"


async def main() -> int:
    config = load_config(ROOT / "config" / "settings.toml")
    ffmpeg = find_ffmpeg(ROOT)
    print(f"ffmpeg: {ffmpeg}")
    downloader = MediaDownloader(
        ROOT, config.downloader, proxy=config.telegram.proxy_url
    )
    item = await downloader.fetch(URL, audio_only=True)
    print(f"kind={item.kind} mime={item.mime} size={item.size} name={item.path.name}")
    print(f"bytes-prefix: {head(item.path)}")
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(item.path)],
        capture_output=True, text=True,
    )
    for line in (probe.stderr or "").splitlines():
        if "Audio:" in line or "Duration:" in line:
            print(line.strip())
    suffix_ok = item.path.suffix.lower() == ".mp3"
    header_ok = "MP3" in head(item.path)
    print(f"RESULT suffix_mp3={suffix_ok} header_mp3={header_ok}")
    item.path.unlink(missing_ok=True)
    print("cleaned up")
    return 0 if (suffix_ok and header_ok) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
