from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from mpp.config import DownloaderConfig
from mpp.downloader import (
    DownloadError,
    DownloadedFile,
    MediaDownloader,
    find_ffmpeg,
    first_url,
    media_kind,
    telegram_method,
    wants_audio,
)


def _downloader(tmp_path: Path, **kwargs) -> MediaDownloader:
    config = kwargs.pop("config", DownloaderConfig(directory=str(tmp_path / "dl")))
    return MediaDownloader(tmp_path, config, **kwargs)


def _fetch(downloader: MediaDownloader, url: str, **kwargs):
    return asyncio.run(downloader.fetch(url, **kwargs))


# ----------------------------------------------------------------- text helpers
def test_first_url_extracts_the_link_without_trailing_dots():
    text = "این رو دانلود کن https://www.instagram.com/reel/abc123/."
    assert first_url(text) == "https://www.instagram.com/reel/abc123/"
    assert first_url("هیچ لینکی نیست") == ""


def test_wants_audio_reads_persian_and_english():
    assert wants_audio("این لینک رو دانلود کن و آهنگشو بده")
    assert wants_audio("please mp3")
    assert not wants_audio("این ویدیو رو بفرست")


def test_media_kind_and_telegram_method():
    assert media_kind("clip.mp4") == "video"
    assert media_kind("song.m4a") == "audio"
    assert media_kind("photo.JPG") == "photo"
    assert media_kind("file.pdf") == "document"
    assert telegram_method("audio") == ("sendAudio", "audio")
    assert telegram_method("unknown") == ("sendDocument", "document")


# -------------------------------------------------------------- direct download
def test_direct_link_is_streamed_to_disk(tmp_path):
    downloader = _downloader(tmp_path)
    downloader._http = lambda url: iter([b"hello", b" world"])
    item = _fetch(downloader, "https://example.com/pic.jpg")
    assert item.kind == "photo"
    assert item.mime == "image/jpeg"
    assert item.path.read_bytes() == b"hello world"
    assert item.size == 11


def test_direct_link_over_the_ceiling_is_refused_and_removed(tmp_path):
    config = DownloaderConfig(directory=str(tmp_path / "dl"), max_mb=1)
    downloader = _downloader(tmp_path, config=config)
    downloader._http = lambda url: iter([b"x" * (2 * 1024 * 1024)])
    with pytest.raises(DownloadError) as failure:
        _fetch(downloader, "https://example.com/big.mp4")
    assert "مگابایت" in str(failure.value)
    assert list((tmp_path / "dl").glob("*")) == []


def test_empty_response_is_an_error(tmp_path):
    downloader = _downloader(tmp_path)
    downloader._http = lambda url: iter([])
    with pytest.raises(DownloadError):
        _fetch(downloader, "https://example.com/empty.jpg")


def test_disabled_downloader_refuses_without_network(tmp_path):
    config = DownloaderConfig(enabled=False, directory=str(tmp_path / "dl"))
    downloader = _downloader(tmp_path, config=config)
    with pytest.raises(DownloadError) as failure:
        _fetch(downloader, "https://example.com/pic.jpg")
    assert "خاموش" in str(failure.value)


def test_invalid_link_is_rejected(tmp_path):
    with pytest.raises(DownloadError):
        _fetch(_downloader(tmp_path), "not a link")


# ------------------------------------------------------------------ site links
class _FakeYDL:
    """Stand-in for yt_dlp.YoutubeDL that writes one small file."""

    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        target = Path(self.options["outtmpl"].replace(
            "%(title).100B-%(id)s.%(ext)s", "clip.mp4"
        ))
        target.write_bytes(b"video-bytes")
        return {"title": "clip title", "requested_downloads": [{"filepath": str(target)}]}


def _fake_module():
    return SimpleNamespace(YoutubeDL=_FakeYDL)


def test_site_link_uses_yt_dlp_and_returns_the_file(tmp_path):
    downloader = _downloader(tmp_path, yt_dlp_factory=_fake_module)
    item = _fetch(downloader, "https://www.instagram.com/reel/abc/")
    assert item.kind == "video"
    assert item.title == "clip title"
    assert item.path.read_bytes() == b"video-bytes"


def test_audio_request_sets_the_bestaudio_format(tmp_path):
    captured: dict = {}

    def factory():
        class _Capture(_FakeYDL):
            def __init__(self, options):
                super().__init__(options)
                captured.update(options)

        return SimpleNamespace(YoutubeDL=_Capture)

    downloader = _downloader(tmp_path, yt_dlp_factory=factory, ffmpeg="")
    _fetch(downloader, "https://youtu.be/abc", audio_only=True)
    assert captured["format"].startswith("bestaudio")
    # No ffmpeg: the original container is sent, no conversion step at all.
    assert "postprocessors" not in captured


def test_audio_request_converts_to_mp3_when_ffmpeg_exists(tmp_path):
    captured: dict = {}
    fake = tmp_path / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
    fake.parent.mkdir(parents=True)
    fake.write_bytes(b"stub")

    def factory():
        class _Capture(_FakeYDL):
            def __init__(self, options):
                super().__init__(options)
                captured.update(options)

        return SimpleNamespace(YoutubeDL=_Capture)

    downloader = _downloader(tmp_path, yt_dlp_factory=factory, ffmpeg=str(fake))
    _fetch(downloader, "https://youtu.be/abc", audio_only=True)
    assert captured["ffmpeg_location"] == str(fake)
    step = captured["postprocessors"][0]
    assert step["key"] == "FFmpegExtractAudio"
    assert step["preferredcodec"] == "mp3"


def test_the_bundled_ffmpeg_under_tools_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr("mpp.downloader.shutil.which", lambda name: None)
    assert find_ffmpeg(tmp_path) is None
    bundled = tmp_path / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"stub")
    assert find_ffmpeg(tmp_path) == str(bundled)


def test_missing_yt_dlp_explains_the_install_command(tmp_path):
    def missing():
        raise ImportError("no module named yt_dlp")

    downloader = _downloader(tmp_path, yt_dlp_factory=missing)
    with pytest.raises(DownloadError) as failure:
        _fetch(downloader, "https://www.instagram.com/reel/abc/")
    assert "yt-dlp" in str(failure.value)


# --------------------------------------------------------------------- pruning
def test_prune_removes_only_old_files(tmp_path):
    config = DownloaderConfig(directory=str(tmp_path / "dl"), keep_hours=1)
    downloader = _downloader(tmp_path, config=config)
    downloader.directory.mkdir(parents=True, exist_ok=True)
    old = downloader.directory / "old.mp4"
    fresh = downloader.directory / "fresh.mp4"
    old.write_bytes(b"x")
    fresh.write_bytes(b"y")
    stale = time.time() - 5 * 3600
    os.utime(old, (stale, stale))
    assert downloader.prune() == 1
    assert not old.exists() and fresh.exists()


# ------------------------------------------------------- bot routing (additive)
def test_any_link_sent_to_the_bot_is_downloaded(app, tmp_path):
    from mpp.admin import AdminBot

    item = DownloadedFile(
        path=tmp_path / "clip.mp4", title="clip", kind="video",
        mime="video/mp4", size=4,
    )

    class _Stub:
        config = DownloaderConfig(directory=str(tmp_path))

        def __init__(self):
            self.calls: list[tuple[str, bool]] = []

        async def fetch(self, url, *, audio_only=False):
            self.calls.append((url, audio_only))
            return item

    stub = _Stub()
    app.downloader = stub
    bot = AdminBot("token", [1], app)
    sent: list[str] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        sent.append(text)

    async def fake_media(chat_id, path, *, kind="document", caption=""):
        return 1

    bot.send = fake_send  # type: ignore[method-assign]
    bot.send_media = fake_media  # type: ignore[method-assign]

    asyncio.run(bot.handle_update({
        "message": {
            "chat": {"id": 1}, "from": {"id": 1},
            "text": "این آهنگو دانلود کن https://example.com/track.zip",
        }
    }))
    assert stub.calls and stub.calls[0][0] == "https://example.com/track.zip"
    assert stub.calls[0][1] is True  # «آهنگ» asks for the audio track
    assert any("دانلود" in text for text in sent)


def test_the_downloaded_file_is_uploaded_as_a_multipart_media(app, tmp_path):
    """T-072 without a real account: the file goes out as the right method."""
    from mpp.admin import AdminBot

    media = tmp_path / "clip.mp4"
    media.write_bytes(b"video")
    item = DownloadedFile(
        path=media, title="clip", kind="video",
        mime="video/mp4", size=5,
    )

    class _Stub:
        config = DownloaderConfig(directory=str(tmp_path))

        async def fetch(self, url, *, audio_only=False):
            return item

    app.downloader = _Stub()
    bot = AdminBot("123456:token", [1], app)
    calls: list[tuple[str, dict, list]] = []

    def fake_transport(method, fields=None, files=None):
        calls.append((method, dict(fields or {}), list(files or [])))
        return {"ok": True, "result": {"message_id": 77}}

    bot._branding_transport = lambda: fake_transport  # type: ignore[method-assign]
    sent: list[str] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        sent.append(text)

    bot.send = fake_send  # type: ignore[method-assign]

    asyncio.run(bot.handle_update({
        "message": {
            "chat": {"id": 1}, "from": {"id": 1},
            "text": "اینو بفرست https://example.com/clip.mp4",
        }
    }))
    assert calls, "no multipart upload happened"
    method, fields, files = calls[0]
    assert method == "sendVideo"
    assert fields["chat_id"] == 1
    assert files[0][0] == "video"
    assert files[0][1] == "clip.mp4"
    assert files[0][2] == b"video"
    assert any("دانلود" in text for text in sent)


def test_plain_admin_text_still_opens_the_panel(app, tmp_path):
    from mpp.admin import AdminBot

    class _Stub:
        config = DownloaderConfig(directory=str(tmp_path))

        async def fetch(self, url, *, audio_only=False):  # pragma: no cover
            raise AssertionError("no link in the message")

    app.downloader = _Stub()
    bot = AdminBot("token", [1], app)
    opened: list[int] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        return None

    async def fake_home(chat_id):
        opened.append(chat_id)

    bot.send = fake_send  # type: ignore[method-assign]
    bot.control_panel.admin_home = fake_home  # type: ignore[method-assign]

    asyncio.run(bot.handle_update({
        "message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "سلام"}
    }))
    assert opened == [1]
