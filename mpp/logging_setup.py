from __future__ import annotations

import logging
import logging.handlers
import re
from collections.abc import Iterable

# A token can be embedded in a Bot API URL (`/bot<id>:<secret>/...`), so do
# not require a leading word boundary before the numeric bot id.
_TOKEN_RE = re.compile(r"(?<!\d)\d{8,12}:[A-Za-z0-9_-]{30,}")
# Legacy session-looking values are still redacted defensively.
_SESSION_RE = re.compile(r"\b1[A-Za-z0-9_\-+/=]{60,}\b")
_HEX_RE = re.compile(r"\b[A-Fa-f0-9]{32,}\b")
_PHONE_RE = re.compile(r"\+\d{10,15}\b")
_ACTIVE_FILTER: RedactionFilter | None = None


def redact_text(value: str, max_len: int | None = None) -> str:
    """Scrub a value outside logging (CLI errors, panel messages).

    ``max_len`` caps what reaches a chat bubble; the panel passes it so a long
    traceback cannot overflow a Telegram message.
    """
    if not value:
        return value
    if _ACTIVE_FILTER is not None:
        redacted = _ACTIVE_FILTER._redact(value)
    else:
        redacted = _PHONE_RE.sub("[PHONE]", _SESSION_RE.sub("[SESSION]", _TOKEN_RE.sub("[BOT_TOKEN]", value)))
        redacted = _HEX_RE.sub("[HEX]", redacted)
    if max_len is not None and len(redacted) > max_len:
        return redacted[: max(0, max_len - 1)] + "…"
    return redacted


class RedactionFilter(logging.Filter):
    """Scrub tokens, session strings and phone numbers from every record."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets: list[str] = []
        self.add_secrets(secrets)

    def add_secrets(self, secrets: Iterable[str]) -> None:
        for secret in secrets:
            if secret and len(secret) >= 6 and secret not in self._secrets:
                self._secrets.append(secret)

    def _redact(self, value: str) -> str:
        if not value:
            return value
        # Longest first so a session containing another secret is fully gone.
        for secret in sorted(self._secrets, key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        value = _TOKEN_RE.sub("[BOT_TOKEN]", value)
        value = _SESSION_RE.sub("[SESSION]", value)
        value = _PHONE_RE.sub("[PHONE]", value)
        value = _HEX_RE.sub("[HEX]", value)
        return value

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._redact(record.msg)
        if record.args:
            record.args = tuple(
                self._redact(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        if record.exc_info:
            record.exc_text = None
        return True


def prune_rotated_logs(log_dir, backup_count: int) -> int:
    """Remove ``mpp.log.N`` files that exceed the configured rotation count.

    A lower cap (for example after moving to a small host) must take effect at
    once instead of waiting many rotations for old 5 MB files to age out.
    """
    removed = 0
    limit = max(0, int(backup_count))
    try:
        candidates = list(log_dir.glob("mpp.log.*"))
    except OSError:
        return 0
    for path in candidates:
        suffix = path.name[len("mpp.log."):]
        if not suffix.isdigit() or int(suffix) <= limit:
            continue
        try:
            path.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    return removed


def configure_logging(level: str, log_dir, max_bytes: int, backup_count: int,
                      secrets: Iterable[str] = ()) -> RedactionFilter:
    global _ACTIVE_FILTER
    log_dir.mkdir(parents=True, exist_ok=True)
    prune_rotated_logs(log_dir, backup_count)
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)

    redaction = RedactionFilter(secrets)
    _ACTIVE_FILTER = redaction

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    console.addFilter(redaction)
    root.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "mpp.log", maxBytes=max(64_000, int(max_bytes)),
        backupCount=max(0, int(backup_count)), encoding="utf-8", delay=True,
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    )
    file_handler.addFilter(redaction)
    root.addHandler(file_handler)

    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return redaction
