"""Link downloader for the manager bot.

The owner sends a link to the bot and gets the media back:

* a direct file URL (``.jpg``/``.mp4``/``.mp3``/``.pdf`` …) is fetched with one
  streaming HTTP GET and a hard size ceiling;
* a site link (Instagram, YouTube, TikTok, Twitter, …) is handed to ``yt-dlp``
  when that optional package is installed;
* ``/mp3`` or a message that asks for «آهنگ» returns the audio track instead
  of the video (ffmpeg is used to convert when it exists, otherwise the
  original m4a/opus track is sent as-is).

The module is deliberately additive and isolated: it owns no database table,
never touches the queue, the scheduler or the delivery manager, and a failed
download only answers the chat. The ceiling exists because the Bot API refuses
a bot upload above 50 MB; the caller turns that into a readable message.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import re
import shutil
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

log = logging.getLogger(__name__)

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
AUDIO_SUFFIXES = frozenset({".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac"})
VIDEO_SUFFIXES = frozenset({".mp4", ".mkv", ".webm", ".mov", ".m4v"})
DOCUMENT_SUFFIXES = frozenset({
    ".pdf", ".zip", ".rar", ".7z", ".apk", ".doc", ".docx", ".xls", ".xlsx",
    ".txt", ".srt", ".vtt",
})
DIRECT_SUFFIXES = IMAGE_SUFFIXES | AUDIO_SUFFIXES | VIDEO_SUFFIXES | DOCUMENT_SUFFIXES

# Explicit types for the containers Windows' mimetypes table does not know
# (otherwise Telegram receives an audio track tagged application/octet-stream).
_MIME = {
    ".m4a": "audio/mp4",
    ".m4v": "video/mp4",
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".webp": "image/webp",
}

# Persian and English words that mean "give me the audio track".
AUDIO_HINTS = ("mp3", "آهنگ", "اهنگ", "صدا", "موزیک", "music", "song", "audio")

_TRAILING = ").,،؛!؟»\"'"


class DownloadError(RuntimeError):
    """A link could not be turned into a file (message is user-facing)."""


class HeavyWorkDeferred(DownloadError):
    """Safe mode refused the job: it can be handed to the owner PC helper."""


@dataclass(frozen=True)
class DownloadedFile:
    """One file ready to be uploaded to Telegram."""

    path: Path
    title: str
    kind: str  # photo | audio | video | document
    mime: str
    size: int

    @property
    def size_label(self) -> str:
        megabytes = self.size / (1024 * 1024)
        if megabytes >= 1:
            return f"{megabytes:.1f} MB"
        return f"{max(1, round(self.size / 1024))} KB"


def first_url(text: str) -> str:
    """The first http(s) link in a message, without trailing punctuation."""
    match = URL_RE.search(str(text or ""))
    if not match:
        return ""
    return match.group(0).rstrip(_TRAILING)


def wants_audio(text: str) -> bool:
    """True when the message asks for the track, not the video."""
    lowered = str(text or "").lower()
    return any(hint in lowered for hint in AUDIO_HINTS)


def find_ffmpeg(root: str | Path | None = None) -> str | None:
    """Locate an ffmpeg binary: PATH first, then the bundled ``tools/`` copy.

    Same convention as the tunnel core (``tools/xray``): a static build can sit
    in ``tools/ffmpeg/bin`` without a system-wide install, and mp3 conversion
    then works for every caller that does not inject its own path.
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    if root is None:
        return None
    base = Path(root) / "tools" / "ffmpeg" / "bin"
    for name in ("ffmpeg.exe", "ffmpeg"):
        candidate = base / name
        if candidate.is_file():
            return str(candidate)
    return None


def media_kind(path: str | Path) -> str:
    suffix = Path(str(path)).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return "photo"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return "document"


def telegram_method(kind: str) -> tuple[str, str]:
    """Bot API method and multipart field for a media kind."""
    return {
        "photo": ("sendPhoto", "photo"),
        "audio": ("sendAudio", "audio"),
        "video": ("sendVideo", "video"),
        "document": ("sendDocument", "document"),
    }.get(kind, ("sendDocument", "document"))


class MediaDownloader:
    """Download a link to a local file, bounded by the Bot API ceiling."""

    def __init__(
        self,
        root: str | Path,
        config: Any = None,
        *,
        http: Callable[[str], tuple[int, Iterator[bytes]]] | None = None,
        yt_dlp_factory: Callable[[], Any] | None = None,
        ffmpeg: str | None = None,
        proxy: str = "",
        heavy_work: bool = True,
        heavy_config: Any = None,
        heavy_gate: Any = None,
    ) -> None:
        from .config import DownloaderConfig, HeavyWorkConfig
        from .heavy_work import HeavyWorkGate

        self.root = Path(root)
        self.config = config or DownloaderConfig()
        raw = Path(str(self.config.directory))
        self.directory = raw if raw.is_absolute() else self.root / raw
        # Seams for tests and for a caller that already holds a transport.
        self._http = http
        self._yt_dlp_factory = yt_dlp_factory
        self._ffmpeg = ffmpeg if ffmpeg is not None else find_ffmpeg(self.root)
        self.proxy = str(proxy or "")
        if heavy_config is not None:
            self.heavy_config = heavy_config
        else:
            self.heavy_config = HeavyWorkConfig(
                enabled=bool(heavy_work), mode="full" if heavy_work else "off"
            )
        # Kept for callers/tests that read the boolean flag.
        self.heavy_work = self.heavy_config.effective_mode != "off"
        self.heavy_gate = heavy_gate or HeavyWorkGate(self.heavy_config)

    # ------------------------------------------------------------------ limits
    @property
    def _safe(self) -> bool:
        return self.heavy_config.effective_mode == "safe"

    @property
    def effective_max_mb(self) -> int:
        base = max(1, int(self.config.max_mb))
        if self._safe:
            return max(1, min(base, int(self.heavy_config.max_download_mb)))
        return base

    @property
    def timeout_seconds(self) -> float:
        base = max(5.0, float(self.config.timeout_seconds))
        if self._safe:
            return max(1.0, min(base, float(self.heavy_config.download_timeout_seconds)))
        return base

    @property
    def max_bytes(self) -> int:
        return self.effective_max_mb * 1024 * 1024

    def _too_big(self, size: int) -> DownloadError:
        if self._safe:
            return HeavyWorkDeferred(
                f"حجم فایل ({size / (1024 * 1024):.1f} MB) از سقف امن سرور "
                f"{self.effective_max_mb} مگابایت بیشتر است؛ برای کامپیوتر کنار گذاشته می‌شود."
            )
        return DownloadError(
            f"حجم فایل بیش از سقف {int(self.config.max_mb)} مگابایت است "
            f"({size / (1024 * 1024):.1f} MB) و تلگرام آن را برای ربات نمی‌پذیرد."
        )

    # ------------------------------------------------------------------ public
    async def fetch(self, url: str, *, audio_only: bool = False) -> DownloadedFile:
        """Download ``url`` and return the file that should be sent back."""
        if not self.heavy_work:
            raise DownloadError(
                "دانلود فایل روی این سرور خاموش است تا حافظه و دیسک پر نشود. "
                "این کار سنگین را روی کامپیوتر مالک انجام بده یا در متغیرهای پنل "
                "MPP_HEAVY_WORK=1 بگذار."
            )
        if not self.config.enabled:
            raise DownloadError("دانلودر در تنظیمات خاموش است ([downloader] enabled).")
        link = first_url(str(url or "")) or str(url or "").strip()
        if not link.lower().startswith(("http://", "https://")):
            raise DownloadError("لینک معتبر نیست؛ یک آدرس http یا https بفرست.")
        if not self.config.directory:
            raise DownloadError("پوشهٔ دانلود تنظیم نشده است.")
        if not self.heavy_gate.try_acquire():
            raise HeavyWorkDeferred(
                "سرور الان یک کار سنگین دیگر انجام می‌دهد؛ این دانلود برای کامپیوتر "
                "کنار گذاشته می‌شود. کمی بعد دوباره تلاش کن."
            )
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            if self._safe:
                try:
                    return await asyncio.wait_for(
                        asyncio.to_thread(self._fetch_blocking, link, bool(audio_only)),
                        timeout=self.timeout_seconds,
                    )
                except TimeoutError as exc:
                    raise HeavyWorkDeferred(
                        f"دانلود در سقف زمان امن سرور ({self.timeout_seconds:g} ثانیه) "
                        "متوقف شد؛ برای کامپیوتر کنار گذاشته می‌شود."
                    ) from exc
            return await asyncio.to_thread(self._fetch_blocking, link, bool(audio_only))
        finally:
            self.heavy_gate.release()

    def prune(self) -> int:
        """Delete downloaded files older than ``keep_hours`` (best effort)."""
        cutoff = time.time() - max(1.0, float(self.config.keep_hours)) * 3600
        removed = 0
        try:
            entries = list(self.directory.glob("*"))
        except OSError:
            return 0
        for entry in entries:
            try:
                if entry.is_file() and entry.stat().st_mtime < cutoff:
                    entry.unlink()
                    removed += 1
            except OSError:  # noqa: PERF203 - one busy file must not stop the rest
                continue
        return removed

    # ----------------------------------------------------------------- blocking
    def _fetch_blocking(self, url: str, audio_only: bool) -> DownloadedFile:
        self.prune()
        suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
        if suffix in DIRECT_SUFFIXES and not audio_only:
            return self._direct(url, suffix)
        return self._site(url, audio_only)

    def _direct(self, url: str, suffix: str) -> DownloadedFile:
        target = self.directory / f"dl-{int(time.time() * 1000)}{suffix or '.bin'}"
        size = 0
        try:
            with target.open("wb") as handle:
                for chunk in self._stream(url):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise self._too_big(size)
                    handle.write(chunk)
        except DownloadError:
            target.unlink(missing_ok=True)
            raise
        except Exception as exc:  # noqa: BLE001 - network/disk error becomes a message
            target.unlink(missing_ok=True)
            raise DownloadError(f"دریافت فایل ممکن نشد: {exc}") from exc
        if size == 0:
            target.unlink(missing_ok=True)
            raise DownloadError("فایل خالی بود.")
        return self._describe(target, title=Path(urllib.parse.urlparse(url).path).stem)

    def _site(self, url: str, audio_only: bool) -> DownloadedFile:
        yt_dlp = self._yt_dlp()
        options: dict[str, Any] = {
            "outtmpl": str(self.directory / "%(title).100B-%(id)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "max_filesize": self.max_bytes,
            "socket_timeout": float(self.timeout_seconds),
            "retries": 2,
        }
        if self.proxy:
            options["proxy"] = self.proxy
        if audio_only:
            if self._ffmpeg:
                options["format"] = "bestaudio/best"
                # A bundled build is not on PATH, so name it explicitly.
                options["ffmpeg_location"] = str(self._ffmpeg)
                options["postprocessors"] = [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": str(self.config.audio_format or "mp3"),
                    "preferredquality": "192",
                }]
            else:
                # No ffmpeg: keep the original audio container (m4a/opus).
                options["format"] = "bestaudio[ext=m4a]/bestaudio/best"
        else:
            options["format"] = "best[ext=mp4]/best"
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=True) or {}
        except DownloadError:
            raise
        except Exception as exc:  # noqa: BLE001 - yt-dlp raises its own family
            raise DownloadError(f"دانلود از این سایت ممکن نشد: {exc}") from exc
        path = self._downloaded_path(info)
        return self._describe(path, title=str(info.get("title") or path.stem))

    def _downloaded_path(self, info: dict[str, Any]) -> Path:
        for entry in info.get("requested_downloads") or []:
            candidate = entry.get("filepath") or entry.get("_filename")
            if candidate and Path(candidate).is_file():
                return Path(candidate)
        candidate = info.get("_filename")
        if candidate and Path(candidate).is_file():
            return Path(candidate)
        raise DownloadError(
            "فایل دانلودشده پیدا نشد (احتمالاً بزرگ‌تر از سقف بود یا سایت اجازه نداد)."
        )

    def _describe(self, path: Path, title: str) -> DownloadedFile:
        size = path.stat().st_size
        if size > self.max_bytes:
            path.unlink(missing_ok=True)
            raise self._too_big(size)
        mime = (
            _MIME.get(path.suffix.lower())
            or mimetypes.guess_type(path.name)[0]
            or "application/octet-stream"
        )
        return DownloadedFile(
            path=path, title=(title or path.stem)[:200], kind=media_kind(path),
            mime=mime, size=size,
        )

    # -------------------------------------------------------------------- seams
    def _stream(self, url: str) -> Iterator[bytes]:
        """Stream a direct file URL, refusing an oversized one before download."""
        if self._http is not None:
            return self._http(url)
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover - httpx is a hard dependency
            raise DownloadError("httpx نصب نیست؛ دریافت فایل ممکن نیست.") from exc

        def iterator() -> Iterator[bytes]:
            with httpx.stream(
                "GET", url, follow_redirects=True,
                timeout=float(self.timeout_seconds),
                headers={"User-Agent": "MPP-downloader/1.0"},
            ) as response:
                response.raise_for_status()
                declared = int(response.headers.get("content-length") or 0)
                if declared and declared > self.max_bytes:
                    raise self._too_big(declared)
                for chunk in response.iter_bytes(64 * 1024):
                    yield chunk

        return iterator()

    def _yt_dlp(self) -> Any:
        try:
            if self._yt_dlp_factory is not None:
                return self._yt_dlp_factory()
            import yt_dlp

            return yt_dlp
        except ImportError as exc:
            raise DownloadError(
                "برای دانلود از اینستاگرام/یوتیوب/تیک‌تاک بستهٔ yt-dlp لازم است: "
                'pip install "mpp[downloader]"'
            ) from exc


__all__ = [
    "DownloadedFile",
    "DownloadError",
    "HeavyWorkDeferred",
    "MediaDownloader",
    "find_ffmpeg",
    "first_url",
    "media_kind",
    "telegram_method",
    "wants_audio",
]
