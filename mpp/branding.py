"""The official face of the service: one welcome, one profile, one banner.

Both the manager bot (the "main" bot customers talk to) and every sub-bot greet
a person from this module, so the banner, the HTML text and the inline links can
never drift between them.

Nothing here raises. A missing banner, a JPEG Telegram refuses or a bot that is
not allowed to send pictures all end with ``False``, and the caller sends the
same HTML as a plain message: a customer must still get the menu.
"""

from __future__ import annotations

import logging
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

Transport = Callable[..., dict[str, Any]]

# ------------------------------------------------------------------ identity
# The owner is Ali Naziri; the support handle is the one advertised everywhere.
OWNER_NAME = "علی نظیری"
SUPPORT_HANDLE = "@Alinazirii"
SUPPORT_URL = "https://t.me/Alinazirii"
CHANNEL_HANDLE = "@atuoforw"
CHANNEL_URL = "https://t.me/atuoforw"

# ------------------------------------------------------------- shipped files
# Both live next to the database after ``ensure_brand_assets`` seeds them.
BRAND_BANNER_NAME = "branding/welcome-banner.jpg"
BRAND_PHOTO_NAME = "branding/subbot-profile.jpg"
# The car photos a sub-bot wears, one per bot; the single avatar above is only
# the fallback for a build that ships without this set.
BRAND_AVATAR_DIR = "branding/avatars"

# Telegram refuses a caption longer than 1024 characters; the welcome rides as
# one, so the editor refuses more instead of silently cutting the text.
CAPTION_LIMIT = 1024

_TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9-]*)(?:\s[^<>]*)?>")
_VOID_TAGS = {"br", "hr", "wbr"}


def fit_html(text: str, limit: int = CAPTION_LIMIT) -> str:
    """Cut HTML to ``limit`` characters without splitting a tag or entity.

    A caption cut in the middle of ``<a href="...">`` (or ``&amp;``) makes
    Telegram reject the whole message, so the cut happens at the last tag or
    entity boundary and every tag still open at that point is closed.
    """
    value = str(text or "")
    if len(value) <= limit:
        return value
    budget = max(0, limit - 1)  # room for the ellipsis
    cut = value[:budget]
    # Never end inside a tag or an entity.
    open_angle = cut.rfind("<")
    if open_angle > cut.rfind(">"):
        cut = cut[:open_angle]
    amp = cut.rfind("&")
    if amp != -1 and ";" not in cut[amp:] and " " not in cut[amp:]:
        cut = cut[:amp]
    # Close whatever is still open, innermost first.
    stack: list[str] = []
    for match in _TAG.finditer(cut):
        name = match.group(1).lower()
        if match.group(0).startswith("</"):
            if name in stack:
                while stack and stack.pop() != name:
                    pass
        elif name not in _VOID_TAGS:
            stack.append(name)
    closers = "".join(f"</{name}>" for name in reversed(stack))
    return f"{cut.rstrip()}…{closers}"

# ---------------------------------------------------------------- bot profile
# A sub-bot is our face, so its BotFather profile (name, bio, about and picture)
# is overwritten with the official brand when it is connected. The owner can put
# any other text/photo here; it lives in the bot's config and is applied on
# every publish. Telegram limits: 64 / 120 / 512 characters, JPEG photo uploaded
# as multipart (Bot API refuses file_id reuse for profile pictures).
DEFAULT_PROFILE: dict[str, str] = {
    "name": "گالری خودرو",
    "short": (
        "پخش خودکار آگهی در ده‌ها گروه تلگرام؛ سرعت، پوشش و گزارش "
        f"لحظه‌ای | پشتیبانی {SUPPORT_HANDLE}"
    ),
    "description": (
        "🚀 سامانهٔ هوشمند فوروارد و پخش خودکار محتوا\n"
        "آگهی یا پست کانال خود را یک‌بار بفرستید؛ ربات آن را بدون تغییر "
        "متن و عکس، به‌صورت خودکار در همهٔ گروه‌های مقصد منتشر می‌کند.\n\n"
        "✅ پخش خودکار در ده‌ها گروه\n"
        "✅ حفظ کامل متن، عکس و آلبوم\n"
        "✅ صف هوشمند و رعایت نرخ ایمن ارسال\n"
        "✅ گزارش لحظه‌ای تحویل و وضعیت گروه‌ها\n"
        "✅ اتصال دو ربات اختصاصی\n"
        "✅ اجرای ۲۴ ساعته روی سیستم خودتان (داده‌ها پیش خودتان می‌ماند)\n\n"
        "📦 تعرفه‌ها و خرید اشتراک: دکمهٔ «مشاهده تعرفه‌ها» در همین ربات\n"
        f"👤 پشتیبانی رسمی: {SUPPORT_HANDLE}"
    ),
    "photo": "",
}

# Sent as the caption of the welcome banner: HTML with the links inside the text.
# Kept short and almost tag-free on purpose: this text is also what an editor
# shows and what a client without a parse mode would render. Only the title is
# bold; both links are bare URLs, which Telegram turns into links in any client
# and which survive a plain-text fallback. `plain_text` strips the rest.
DEFAULT_WELCOME = (
    "💎 <b>به سامانه فورواردر خوش آمدید</b>\n\n"
    "پست کانال خود را یک‌بار بفرستید؛ ربات آن را بدون تغییر متن و عکس در "
    "گروه‌های مقصد منتشر می‌کند.\n\n"
    "▫️ فوروارد خودکار، صف هوشمند، گزارش لحظه‌ای\n"
    "▫️ اتصال دو ربات اختصاصی\n"
    "▫️ اجرای ۲۴ ساعته روی سیستم خودتان\n\n"
    f"📢 کانال رسمی: {CHANNEL_URL}\n"
    f"👤 پشتیبانی: {OWNER_NAME} — {SUPPORT_URL}\n\n"
    "👇 یکی از گزینه‌های زیر را انتخاب کنید:"
)

# A per-bot file_id lives in memory while the process runs; sub-bots also store
# theirs in the database so a restart does not re-upload the JPEG.
_FILE_IDS: dict[str, tuple[str, str]] = {}
_BANNER_CACHE: dict[str, tuple[float, str, bytes]] = {}

#: ``<b>``, ``<a href>`` and friends: what a plain-text message must not show.
_TAG_RE = re.compile(r"<[^>]+>")


def plain_text(text: str) -> str:
    """The same welcome without tags, for a client/transport without HTML.

    Telegram refuses a malformed entity, an old client shows the tags, and an
    editor shows the markup: in every one of those cases the message must still
    read like a sentence about the service, not like a snippet of HTML.
    """
    return _TAG_RE.sub("", text or "").strip()


# --------------------------------------------------------------------- assets
def _source_branding_dir() -> Path | None:
    """Where the shipped JPEGs live, in a source tree or inside the bundle."""
    here = Path(__file__).resolve().parent
    candidates = []
    bundle = getattr(sys, "_MEIPASS", "")
    if bundle:
        candidates.append(Path(bundle) / "assets" / "branding")
    candidates.append(here.parent / "assets" / "branding")
    candidates.append(here / "assets" / "branding")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def ensure_brand_assets(data_dir: Any) -> list[str]:
    """Copy the shipped banner and avatar next to the database, once.

    Without this the welcome has no picture and a new sub-bot keeps the avatar
    its previous owner left in BotFather: both files only ship inside the
    package, while everything reads them from ``<data>/branding``.
    """
    if data_dir is None:
        return []
    source = _source_branding_dir()
    if source is None:
        return []
    target = Path(data_dir) / "branding"
    copied: list[str] = []
    try:
        target.mkdir(parents=True, exist_ok=True)
        for name in (BRAND_BANNER_NAME, BRAND_PHOTO_NAME):
            origin = source / Path(name).name
            destination = Path(data_dir) / name
            if not origin.is_file() or destination.exists():
                continue
            shutil.copyfile(origin, destination)
            copied.append(Path(name).name)
        # The car photos each sub-bot wears ship as a folder, so a fresh
        # install has one picture per bot instead of a single shared avatar.
        folder = Path(BRAND_AVATAR_DIR).name
        avatar_source = source / folder
        if avatar_source.is_dir():
            avatar_target = Path(data_dir) / BRAND_AVATAR_DIR
            avatar_target.mkdir(parents=True, exist_ok=True)
            for origin in sorted(avatar_source.glob("*.jpg")):
                destination = avatar_target / origin.name
                if destination.exists():
                    continue
                shutil.copyfile(origin, destination)
                copied.append(f"{folder}/{origin.name}")
    except OSError:
        log.warning("could not seed the branding assets", exc_info=True)
    return copied


def _brand_path(app: Any, name: str) -> str:
    data_dir = getattr(getattr(app, "config", None), "data_dir", None)
    if data_dir is None:
        return ""
    path = Path(data_dir) / name
    return str(path) if path.is_file() else ""


def brand_avatar_paths(app: Any) -> list[str]:
    """The shipped car photos, sorted, that the sub-bots wear in turn."""
    data_dir = getattr(getattr(app, "config", None), "data_dir", None)
    if data_dir is None:
        return []
    folder = Path(data_dir) / BRAND_AVATAR_DIR
    if not folder.is_dir():
        return []
    return [str(path) for path in sorted(folder.glob("*.jpg"))]


def brand_photo_path(app: Any, account_id: Any = 0) -> str:
    """The picture a sub-bot wears: its own car photo, or the single avatar.

    Every sub-bot takes one picture from the shipped set by ``account_id``, so
    a gallery of bots does not show the same car on all of them; a build
    without the set keeps the single official avatar.
    """
    avatars = brand_avatar_paths(app)
    if avatars:
        try:
            index = abs(int(account_id or 0))
        except (TypeError, ValueError):
            index = 0
        return avatars[index % len(avatars)]
    return _brand_path(app, BRAND_PHOTO_NAME)


def brand_banner_path(app: Any) -> str:
    """The welcome banner that ships beside the database, if it is there."""
    return _brand_path(app, BRAND_BANNER_NAME)


def banner_stamp(path: str) -> str:
    """The banner's mtime, so a replaced JPEG retires the cached file_id."""
    if not path:
        return ""
    try:
        return str(int(Path(path).stat().st_mtime))
    except OSError:
        return ""


def _banner_bytes(path: str) -> tuple[str, bytes]:
    """Read the banner once; a running bot must not re-read it per /start."""
    file = Path(path)
    stamp = file.stat().st_mtime
    cached = _BANNER_CACHE.get(path)
    if cached and cached[0] == stamp:
        return cached[1], cached[2]
    content = file.read_bytes()
    _BANNER_CACHE[path] = (stamp, file.name, content)
    return file.name, content


def _photo_file_id(reply: Any) -> str:
    """The largest size's file_id from a sendPhoto result (empty if absent)."""
    if not isinstance(reply, dict) or not reply.get("ok"):
        return ""
    sizes = ((reply.get("result") or {}).get("photo") or [])
    for size in reversed(sizes):
        value = str((size or {}).get("file_id") or "")
        if value:
            return value
    return ""


# -------------------------------------------------------------------- welcome
def _send_photo(
    call: Transport,
    chat_id: Any,
    text: str,
    markup: dict[str, Any] | None,
    *,
    file_id: str = "",
    files: list[tuple[str, str, bytes, str]] | None = None,
) -> dict[str, Any] | None:
    """One sendPhoto; ``None`` when it did not succeed (never raises)."""
    fields: dict[str, Any] = {
        "chat_id": chat_id,
        "caption": fit_html(str(text or ""), CAPTION_LIMIT),
        "parse_mode": "HTML",
    }
    if file_id:
        fields["photo"] = file_id
    if markup:
        fields["reply_markup"] = markup
    try:
        reply = call("sendPhoto", fields, files=files) if files else call(
            "sendPhoto", fields
        )
    except TypeError:  # a JSON-only transport cannot upload; that is a no
        return None
    except Exception:  # noqa: BLE001 - the caller falls back to the text
        log.debug("welcome banner could not be sent", exc_info=True)
        return None
    if not isinstance(reply, dict) or not reply.get("ok"):
        return None
    return reply


def deliver_welcome(
    call: Transport,
    chat_id: Any,
    *,
    app: Any = None,
    text: str = DEFAULT_WELCOME,
    markup: dict[str, Any] | None = None,
    file_id: str = "",
    stamp: str = "",
    save: Callable[[str, str], None] | None = None,
    key: str = "",
) -> bool:
    """Send the banner with the welcome as its caption; ``False`` means no photo.

    The order is cheapest first: this process's file_id, the one stored with the
    bot, one upload of the local JPEG, and only then the caller's plain text.
    Every refusal (a revoked file_id, a bad caption, a closed tunnel) is a
    ``False``, so the greeting is never half-sent.
    """
    banner = brand_banner_path(app)
    current = banner_stamp(banner)
    cached = _FILE_IDS.get(key) if key else None
    if cached and cached[1] and (not banner or cached[0] == current):
        if _send_photo(call, chat_id, text, markup, file_id=cached[1]):
            return True
        _FILE_IDS.pop(key, None)
    if file_id and (not banner or current == stamp):
        if _send_photo(call, chat_id, text, markup, file_id=file_id):
            return True
    if banner:
        try:
            name, content = _banner_bytes(banner)
        except OSError:
            name, content = "", b""
        if content:
            reply = _send_photo(
                call, chat_id, text, markup,
                files=[("photo", name, content, "image/jpeg")],
            )
            if reply is not None:
                new_id = _photo_file_id(reply)
                if new_id and key:
                    _FILE_IDS[key] = (current, new_id)
                if new_id and save is not None:
                    save(new_id, current)
                return True
    return False
