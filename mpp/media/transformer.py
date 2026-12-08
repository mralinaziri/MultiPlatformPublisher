"""Story/media preparation shared by every publication engine.

Two jobs live here:

1. **9:16 fitting.** Any still image becomes a 1080×1920 JPEG: the original is
   contained (never cropped) over a blurred or gradient canvas. This is what
   Instagram Stories, Rubika story cards and any future vertical target get.
2. **Text → story card.** A Telegram text post has no image at all. It is
   rendered as a readable Persian/English card using a system font, with a
   small hand-written Arabic/Persian shaper so the letters connect even when
   Pillow was built without libraqm (the default on Windows).

Everything degrades safely: Pillow is optional, ffmpeg is optional, and every
public function returns ``None`` instead of raising when a dependency is
missing. Delivery code turns ``None`` into an explicit, reviewable error.
"""

from __future__ import annotations

import hashlib
import logging
import math
import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

try:  # pragma: no cover - optional dependency
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

    PIL_AVAILABLE = True
except Exception:  # noqa: BLE001 - Pillow is optional
    log.debug("module: ignored error", exc_info=True)
    PIL_AVAILABLE = False

STORY_WIDTH = 1080
STORY_HEIGHT = 1920
STORY_MIME = "image/jpeg"
VERTICAL_TARGETS = frozenset({"story", "stories", "9:16", "vertical", "portrait"})


@dataclass(frozen=True)
class StoryAsset:
    path: Path
    width: int
    height: int
    mime_type: str = STORY_MIME
    kind: str = "image"  # image | video
    source_kind: str = "image"
    note: str = ""

    def as_tuple(self) -> tuple[str, str, int, int, int]:
        return (
            str(self.path),
            self.mime_type,
            self.path.stat().st_size if self.path.exists() else 0,
            self.width,
            self.height,
        )


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def _out_path(out_dir: Path, key: str, suffix: str = ".jpg") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:20]
    return out_dir / f"story-{digest}{suffix}"


def _font(size: int, bold: bool = False):
    """Pick the best installed Persian-capable font, else Pillow's default."""
    if not PIL_AVAILABLE:
        return None
    candidates = []
    if bold:
        candidates += [
            r"C:\Windows\Fonts\Vazir-Bold.ttf",
            r"C:\Windows\Fonts\BNaznnBd.ttf",
            r"C:\Windows\Fonts\tahomabd.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        ]
    candidates += [
        r"C:\Windows\Fonts\Vazir-Regular.ttf",
        r"C:\Windows\Fonts\Vazir.ttf",
        r"C:\Windows\Fonts\Vazir-Regular-FD.ttf",
        r"C:\Windows\Fonts\BNazanin.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:  # try the next font
                log.debug("font candidate failed: %s", candidate, exc_info=True)
                continue
    try:
        return ImageFont.load_default(size=size)
    except (AttributeError, TypeError, ValueError):  # very old Pillow
        return ImageFont.load_default()


# --------------------------------------------------------------------- shaping

# (isolated, final, initial, medial). Empty means the letter does not join the
# following letter; final forms are provided for every letter that joins the
# preceding one.
_ARABIC_FORMS: dict[str, tuple[str, str, str, str]] = {
    "\u0621": ("\ufe80", "", "", ""),  # hamza
    "\u0622": ("\ufe81", "\ufe82", "", ""),
    "\u0623": ("\ufe83", "\ufe84", "", ""),
    "\u0624": ("\ufe85", "\ufe86", "", ""),
    "\u0625": ("\ufe87", "\ufe88", "", ""),
    "\u0626": ("\ufe89", "\ufe8a", "\ufe8b", "\ufe8c"),
    "\u0627": ("\ufe8d", "\ufe8e", "", ""),
    "\u0628": ("\ufe8f", "\ufe90", "\ufe91", "\ufe92"),
    "\u0629": ("\ufe93", "\ufe94", "", ""),
    "\u062a": ("\ufe95", "\ufe96", "\ufe97", "\ufe98"),
    "\u062b": ("\ufe99", "\ufe9a", "\ufe9b", "\ufe9c"),
    "\u062c": ("\ufe9d", "\ufe9e", "\ufe9f", "\ufea0"),
    "\u062d": ("\ufea1", "\ufea2", "\ufea3", "\ufea4"),
    "\u062e": ("\ufea5", "\ufea6", "\ufea7", "\ufea8"),
    "\u062f": ("\ufea9", "\ufeaa", "", ""),
    "\u0630": ("\ufeab", "\ufeac", "", ""),
    "\u0631": ("\ufead", "\ufeae", "", ""),
    "\u0632": ("\ufeaf", "\ufeb0", "", ""),
    "\u0633": ("\ufeb1", "\ufeb2", "\ufeb3", "\ufeb4"),
    "\u0634": ("\ufeb5", "\ufeb6", "\ufeb7", "\ufeb8"),
    "\u0635": ("\ufeb9", "\ufeba", "\ufebb", "\ufebc"),
    "\u0636": ("\ufebd", "\ufebe", "\ufebf", "\ufec0"),
    "\u0637": ("\ufec1", "\ufec2", "\ufec3", "\ufec4"),
    "\u0638": ("\ufec5", "\ufec6", "\ufec7", "\ufec8"),
    "\u0639": ("\ufec9", "\ufeca", "\ufecb", "\ufecc"),
    "\u063a": ("\ufecd", "\ufece", "\ufecf", "\ufed0"),
    "\u0640": ("\u0640", "\u0640", "\u0640", "\u0640"),  # tatweel
    "\u0641": ("\ufed1", "\ufed2", "\ufed3", "\ufed4"),
    "\u0642": ("\ufed5", "\ufed6", "\ufed7", "\ufed8"),
    "\u0643": ("\ufed9", "\ufeda", "\ufedb", "\ufedc"),
    "\u0644": ("\ufedd", "\ufede", "\ufedf", "\ufee0"),
    "\u0645": ("\ufee1", "\ufee2", "\ufee3", "\ufee4"),
    "\u0646": ("\ufee5", "\ufee6", "\ufee7", "\ufee8"),
    "\u0647": ("\ufee9", "\ufeea", "\ufeeb", "\ufeec"),
    "\u0648": ("\ufeed", "\ufeee", "", ""),
    "\u0649": ("\ufeef", "\ufef0", "", ""),
    "\u064a": ("\ufef1", "\ufef2", "\ufef3", "\ufef4"),
    # Persian additions
    "\u067e": ("\ufb56", "\ufb57", "\ufb58", "\ufb59"),
    "\u0686": ("\ufb7a", "\ufb7b", "\ufb7c", "\ufb7d"),
    "\u0698": ("\ufb8a", "\ufb8b", "", ""),
    "\u06a9": ("\ufb8e", "\ufb8f", "\ufb90", "\ufb91"),
    "\u06af": ("\ufb92", "\ufb93", "\ufb94", "\ufb95"),
    "\u06cc": ("\ufbfc", "\ufbfd", "\ufbfe", "\ufbff"),
}

_LAM_ALEF = {
    "\u0622": ("\ufef5", "\ufef6"),
    "\u0623": ("\ufef7", "\ufef8"),
    "\u0625": ("\ufef9", "\ufefa"),
    "\u0627": ("\ufefb", "\ufefc"),
}

_DIACRITICS = set("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655\u0670")


def _is_arabic(char: str) -> bool:
    code = ord(char)
    return (
        0x0600 <= code <= 0x06FF
        or 0x0750 <= code <= 0x077F
        or 0x08A0 <= code <= 0x08FF
        or 0xFB50 <= code <= 0xFDFF
        or 0xFE70 <= code <= 0xFEFF
    )


def _can_join_forward(char: str) -> bool:
    forms = _ARABIC_FORMS.get(char)
    return bool(forms and forms[2])


def _can_join_backward(char: str) -> bool:
    forms = _ARABIC_FORMS.get(char)
    return bool(forms and forms[1])


def _shape_arabic(text: str) -> str:
    """Shape one Arabic/Persian run into presentation forms (logical order)."""
    chars = [c for c in text if c not in _DIACRITICS]
    output: list[str] = []
    index = 0
    while index < len(chars):
        char = chars[index]
        # Lam + alef family becomes one mandatory ligature glyph.
        if char == "\u0644" and index + 1 < len(chars) and chars[index + 1] in _LAM_ALEF:
            alef = chars[index + 1]
            isolated, final = _LAM_ALEF[alef]
            previous_joins = bool(output) and _can_join_forward(chars[index - 1])
            output.append(final if previous_joins else isolated)
            index += 2
            continue
        forms = _ARABIC_FORMS.get(char)
        if forms is None:
            output.append(char)
            index += 1
            continue
        previous_joins = index > 0 and _can_join_forward(chars[index - 1])
        next_joins = index + 1 < len(chars) and _can_join_backward(chars[index + 1])
        if previous_joins and next_joins and forms[3]:
            output.append(forms[3])
        elif previous_joins and forms[1]:
            output.append(forms[1])
        elif next_joins and forms[2]:
            output.append(forms[2])
        else:
            output.append(forms[0])
        index += 1
    return "".join(output)


def shape_rtl(text: str) -> str:
    """Return a visually ordered string Pillow can draw left-to-right.

    Arabic/Persian runs are shaped and reversed; Latin words and digits keep
    their own left-to-right direction. A full Unicode bidi implementation is
    unnecessary for story cards, which are short lines of mixed prose.
    """
    if not text:
        return ""
    runs: list[tuple[str, str]] = []  # (kind, text)
    for char in text:
        if _is_arabic(char):
            kind = "ar"
        elif char.isspace():
            kind = "space"
        else:
            kind = "ltr"
        if runs and runs[-1][0] == kind:
            runs[-1] = (kind, runs[-1][1] + char)
        else:
            runs.append((kind, char))
    visual: list[str] = []
    for kind, value in reversed(runs):
        if kind == "ar":
            shaped = _shape_arabic(value)
            visual.append("".join(reversed(shaped)))
        else:
            visual.append(value)
    return "".join(visual)


# ------------------------------------------------------------------ backgrounds


def _lerp(a: int, b: int, t: float) -> int:
    return max(0, min(255, int(a + (b - a) * t)))


def _gradient(size: tuple[int, int], top: tuple[int, int, int],
              bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    strip = Image.new("RGB", (1, height))
    pixels = strip.load()
    for y in range(height):
        t = y / max(1, height - 1)
        pixels[0, y] = (
            _lerp(top[0], bottom[0], t),
            _lerp(top[1], bottom[1], t),
            _lerp(top[2], bottom[2], t),
        )
    return strip.resize((width, height), Image.Resampling.BILINEAR)


def _decorate(canvas: Image.Image, seed: str) -> Image.Image:
    """Subtle glass circles + grid; deterministic per content hash."""
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    digest = hashlib.sha256(seed.encode("utf-8", "replace")).digest()
    for index in range(6):
        size = 160 + digest[index] * 2
        x = (digest[index * 2] * 7) % STORY_WIDTH
        y = (digest[index * 3] * 11) % STORY_HEIGHT
        color = (
            digest[index] % 90 + 40,
            digest[index + 2] % 120 + 80,
            220,
            16 + digest[index] % 18,
        )
        draw.ellipse((x - size, y - size, x + size, y + size), fill=color)
    for x in range(0, STORY_WIDTH, 90):
        draw.line((x, 0, x, STORY_HEIGHT), fill=(255, 255, 255, 5), width=1)
    return Image.alpha_composite(canvas.convert("RGBA"), overlay)


def _wrap_visual(text: str, font, max_width: int) -> list[str]:
    """Wrap logical text, measuring the shaped (visual) line."""
    lines: list[str] = []
    for paragraph in str(text).replace("\r", "").split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            lines.append("")
            continue
        words = paragraph.split()
        current: list[str] = []
        for word in words:
            candidate = " ".join(current + [word])
            if current and font.getlength(shape_rtl(candidate)) > max_width:
                lines.append(" ".join(current))
                current = [word]
            else:
                current.append(word)
        if current:
            lines.append(" ".join(current))
    return lines


def _fit_font(text: str, max_width: int, max_height: int, *,
              start: int = 64, minimum: int = 30, bold: bool = False):
    for size in range(start, minimum - 1, -2):
        font = _font(size, bold=bold)
        if font is None:
            return None, []
        lines = _wrap_visual(text, font, max_width)
        line_height = int(size * 1.65)
        if len(lines) * line_height <= max_height and all(
            font.getlength(shape_rtl(line)) <= max_width for line in lines
        ):
            return font, lines
    font = _font(minimum, bold=bold)
    return font, _wrap_visual(text, font, max_width) if font else []


def text_story_card(text: str, out_dir: Path, *, title: str = "",
                    footer: str = "MultiPlatformPublisher",
                    max_chars: int = 900) -> StoryAsset | None:
    """Render a Telegram text post as a readable vertical story card."""
    if not PIL_AVAILABLE:
        return None
    body = str(text or "").strip()
    if not body:
        return None
    body = body[:max_chars]
    canvas = _gradient((STORY_WIDTH, STORY_HEIGHT), (12, 24, 44), (4, 9, 18))
    canvas = _decorate(canvas, body)
    draw = ImageDraw.Draw(canvas)

    # Top accent and title.
    draw.rounded_rectangle((70, 96, STORY_WIDTH - 70, 112), radius=8,
                           fill=(59, 130, 246, 235))
    if title:
        title_font = _font(40, bold=True)
        if title_font is not None:
            draw.text((STORY_WIDTH - 80, 142), shape_rtl(title[:80]),
                      font=title_font, fill=(190, 214, 240), anchor="ra")
    else:
        small = _font(30, bold=True)
        if small is not None:
            draw.text((STORY_WIDTH - 80, 138), "MultiPlatformPublisher",
                      font=small, fill=(120, 170, 230), anchor="ra")

    body_top = 330
    body_bottom = STORY_HEIGHT - 260
    font, lines = _fit_font(body, STORY_WIDTH - 190, body_bottom - body_top)
    if font is None:
        return None
    line_height = int(font.size * 1.65) if hasattr(font, "size") else 80
    total = len(lines) * line_height
    y = body_top + max(0, (body_bottom - body_top - total) // 2)
    for line in lines:
        if line:
            draw.text(
                (STORY_WIDTH - 95, y), shape_rtl(line),
                font=font, fill=(240, 246, 255), anchor="ra",
            )
        y += line_height

    # Footer chip.
    draw.rounded_rectangle(
        (70, STORY_HEIGHT - 190, STORY_WIDTH - 70, STORY_HEIGHT - 100),
        radius=26, fill=(255, 255, 255, 16),
        outline=(59, 130, 246, 90), width=2,
    )
    footer_font = _font(28)
    if footer_font is not None:
        draw.text((STORY_WIDTH - 100, STORY_HEIGHT - 145), shape_rtl(footer),
                  font=footer_font, fill=(150, 190, 235), anchor="rm")

    path = _out_path(out_dir, f"text:{body[:200]}", ".jpg")
    canvas.convert("RGB").save(path, format="JPEG", quality=91, optimize=True)
    return StoryAsset(path=path, width=STORY_WIDTH, height=STORY_HEIGHT,
                      source_kind="text", note="text-card")


def fit_image_story(source: Path, out_dir: Path, *, text: str = "",
                    background: str = "blur") -> StoryAsset | None:
    """Fit one image to 1080×1920 with a blurred or gradient background."""
    if not PIL_AVAILABLE:
        return None
    source = Path(source)
    if not source.exists():
        return None
    try:
        with Image.open(source) as opened:
            opened = ImageOps.exif_transpose(opened)
            foreground = opened.convert("RGB")
    except Exception:  # noqa: BLE001 - not an image
        log.debug("fit_image_story: ignored error", exc_info=True)
        return None

    if background == "gradient":
        small = foreground.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        canvas = _gradient(
            (STORY_WIDTH, STORY_HEIGHT),
            tuple(min(255, c + 26) for c in small),
            tuple(max(0, c // 4) for c in small),
        )
    else:
        cover_scale = max(STORY_WIDTH / foreground.width, STORY_HEIGHT / foreground.height)
        cover = foreground.resize(
            (max(1, math.ceil(foreground.width * cover_scale)),
             max(1, math.ceil(foreground.height * cover_scale))),
            Image.Resampling.LANCZOS,
        )
        left = max(0, (cover.width - STORY_WIDTH) // 2)
        top = max(0, (cover.height - STORY_HEIGHT) // 2)
        cover = cover.crop((left, top, left + STORY_WIDTH, top + STORY_HEIGHT))
        canvas = cover.filter(ImageFilter.GaussianBlur(radius=32))
        shade = Image.new("RGB", canvas.size, (2, 6, 12))
        canvas = Image.blend(canvas, shade, 0.42)

    canvas = _decorate(canvas, str(source.name))
    padding = 70
    max_w = STORY_WIDTH - padding * 2
    max_h = STORY_HEIGHT - padding * 2
    scale = min(max_w / foreground.width, max_h / foreground.height, 1.0)
    target = foreground.resize(
        (max(1, int(foreground.width * scale)),
         max(1, int(foreground.height * scale))),
        Image.Resampling.LANCZOS,
    )

    # Rounded corners + soft shadow.
    mask = Image.new("L", target.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, target.width - 1, target.height - 1), radius=36, fill=255
    )
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    x = (STORY_WIDTH - target.width) // 2
    y = (STORY_HEIGHT - target.height) // 2
    ImageDraw.Draw(shadow).rounded_rectangle(
        (x + 10, y + 18, x + target.width + 10, y + target.height + 18),
        radius=36, fill=(0, 0, 0, 120),
    )
    canvas = Image.alpha_composite(canvas.convert("RGBA"), shadow.filter(ImageFilter.GaussianBlur(18)))
    canvas.paste(target, (x, y), mask)

    if text:
        draw = ImageDraw.Draw(canvas)
        panel_h = 300
        panel = Image.new("RGBA", (STORY_WIDTH, panel_h), (3, 8, 16, 205))
        canvas.alpha_composite(panel, (0, STORY_HEIGHT - panel_h))
        draw = ImageDraw.Draw(canvas)
        font, lines = _fit_font(text, STORY_WIDTH - 180, panel_h - 90,
                                start=44, minimum=26)
        if font is not None:
            line_height = int(font.size * 1.55)
            total = len(lines) * line_height
            ty = STORY_HEIGHT - panel_h + (panel_h - total) // 2
            for line in lines[:5]:
                draw.text((STORY_WIDTH - 90, ty), shape_rtl(line),
                          font=font, fill=(240, 246, 255), anchor="ra")
                ty += line_height

    path = _out_path(out_dir, f"image:{source.stem}:{source.stat().st_mtime}",
                     ".jpg")
    canvas.convert("RGB").save(path, format="JPEG", quality=90, optimize=True)
    return StoryAsset(path=path, width=STORY_WIDTH, height=STORY_HEIGHT,
                      source_kind="image")


def fit_video_story(source: Path, out_dir: Path) -> StoryAsset | None:
    """Transcode a video to a 1080×1920 blurred-background MP4 (needs ffmpeg)."""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return None
    source = Path(source)
    if not source.exists():
        return None
    target = _out_path(out_dir, f"video:{source.stem}:{source.stat().st_mtime}",
                       ".mp4")
    filter_graph = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=24:5[bg];"
        "[0:v]scale=1080:1920:force_original_aspect_ratio=decrease[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
    )
    cmd = [
        ffmpeg, "-y", "-loglevel", "error", "-i", str(source),
        "-filter_complex", filter_graph, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        "-t", "59", str(target),
    ]
    try:
        completed = subprocess.run(
            cmd, capture_output=True, timeout=300, check=False,
        )
    except Exception:  # noqa: BLE001 - ffmpeg optional
        log.debug("fit_video_story: ignored error", exc_info=True)
        return None
    if completed.returncode != 0 or not target.exists():
        return None
    return StoryAsset(path=target, width=STORY_WIDTH, height=STORY_HEIGHT,
                      mime_type="video/mp4", kind="video", source_kind="video")


def transform_for_story(
    *, text: str = "", media_paths: Iterable[str | Path] = (),
    mime_types: Iterable[str] = (), out_dir: str | Path,
    title: str = "", background: str = "blur",
) -> StoryAsset | None:
    """The narrow, single entry point delivery code calls for story targets.

    Preference order: image → video (ffmpeg) → text card. A video without
    ffmpeg still gets a text card when the post has text, so a caption is never
    silently lost.
    """
    if not PIL_AVAILABLE:
        return None
    out = Path(out_dir)
    paths = [Path(item) for item in media_paths]
    mimes = list(mime_types)
    for index, path in enumerate(paths):
        mime = mimes[index] if index < len(mimes) else ""
        suffix = path.suffix.lower()
        is_video = mime.startswith("video/") or suffix in {".mp4", ".mov", ".mkv", ".webm", ".avi"}
        if is_video:
            asset = fit_video_story(path, out)
            if asset is not None:
                return asset
            continue
        asset = fit_image_story(path, out, text=text, background=background)
        if asset is not None:
            return asset
    if text.strip():
        return text_story_card(text, out, title=title)
    return None


__all__ = [
    "PIL_AVAILABLE",
    "STORY_HEIGHT",
    "STORY_MIME",
    "STORY_WIDTH",
    "VERTICAL_TARGETS",
    "StoryAsset",
    "ffmpeg_path",
    "fit_image_story",
    "fit_video_story",
    "shape_rtl",
    "text_story_card",
    "transform_for_story",
]
