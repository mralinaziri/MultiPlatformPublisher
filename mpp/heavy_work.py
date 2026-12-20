"""Safe heavy-work limits for a 512 MB host.

One shared gate bounds concurrent heavy jobs (downloader, story processing).
The limits themselves live in :class:`mpp.config.HeavyWorkConfig`; a job that
does not fit the safe envelope is refused with a clear message instead of
risking an OOM kill, and the downloader request is handed to the owner PC.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator

from .config import HeavyWorkConfig


class HeavyWorkGate:
    """Non-blocking slot counter for heavy work.

    In ``safe`` mode at most ``max_concurrent`` (default 1) heavy jobs run at
    the same time. In ``full``/``off`` mode the gate never blocks; callers
    check the mode themselves before doing heavy work.
    """

    def __init__(self, config: HeavyWorkConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._active = 0

    @property
    def mode(self) -> str:
        return self.config.effective_mode

    @property
    def active(self) -> int:
        return self._active

    def try_acquire(self) -> bool:
        if self.mode != "safe":
            return True
        with self._lock:
            if self._active >= max(1, int(self.config.max_concurrent)):
                return False
            self._active += 1
            return True

    def release(self) -> None:
        if self.mode != "safe":
            return
        with self._lock:
            self._active = max(0, self._active - 1)

    @contextmanager
    def slot(self) -> Iterator[bool]:
        acquired = self.try_acquire()
        try:
            yield acquired
        finally:
            if acquired:
                self.release()


def story_limit_problem(
    media_items: list[tuple[Any, ...]],
    config: HeavyWorkConfig,
) -> str | None:
    """Return a short English reason when story input is too big for safe mode.

    ``media_items`` are ``(path, mime_type, size_bytes, width, height)`` tuples
    from the delivery row. File size is always checked; pixel dimensions use the
    stored width/height, or the image header via Pillow when available.
    """
    if config.effective_mode != "safe":
        return None
    max_bytes = int(float(config.max_story_mb) * 1024 * 1024)
    max_pixels = int(config.max_story_pixels)
    total = 0
    for item in media_items:
        path = item[0] if len(item) > 0 else ""
        mime = str(item[1] if len(item) > 1 else "").lower()
        size = int(item[2] or 0) if len(item) > 2 else 0
        width = int(item[3] or 0) if len(item) > 3 else 0
        height = int(item[4] or 0) if len(item) > 4 else 0
        if not size and path:
            try:
                from pathlib import Path

                size = Path(str(path)).stat().st_size
            except OSError:
                size = 0
        total += size
        if mime.startswith("image/") and (not width or not height) and path:
            try:
                from PIL import Image

                with Image.open(str(path)) as image:
                    width, height = image.size
            except Exception:  # noqa: BLE001 - Pillow is optional
                width, height = 0, 0
        if width and height and width * height > max_pixels:
            return (
                f"image is {width}x{height} ({width * height:,} pixels), "
                f"above the server safe limit of {max_pixels:,} pixels"
            )
    if total > max_bytes:
        return (
            f"story media is {total / (1024 * 1024):.1f} MB, above the server "
            f"safe limit of {float(config.max_story_mb):g} MB"
        )
    return None
