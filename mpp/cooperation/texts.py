"""Persian views of the cooperation flow (messages + inline keyboards).

Pure functions: no database, no network. Both the manager bot and every sub-bot
render the same texts, so one volunteer sees one consistent flow.

Phase 3 adds the six-item menu, the mission buttons that each do one real thing,
the progress line and the report/decision views. A keyboard button always has a
service method behind it; there is no decorative button here.
"""

from __future__ import annotations

from typing import Any

from ..branding import SUPPORT_HANDLE, SUPPORT_URL

WELCOME_TEXT = (
    "🤝 همکاری با ما\n\n"
    "می‌تونی با اضافه‌کردن ربات‌های مجموعه به گروه‌های تلگرامی به ما کمک کنی.\n"
    "در هر مرحله یک گروه به تو می‌دهیم و می‌گوییم کدام ربات‌ها را باید به آن اضافه کنی.\n"
    "بعد از اینکه اضافه کردی و دکمهٔ «انجام شد، بررسی کن» را زدی، خودِ سیستم "
    "عضویت را با Bot API بررسی می‌کند.\n\n"
    "اگر در گروهی نتوانستی ربات را اضافه کنی، یکی از دکمه‌های گزارش را بزن. "
    "گزارش تو گروه را حذف نمی‌کند؛ برای بررسی به مدیر می‌رود.\n\n"
    "یک نکتهٔ مهم و واقعی: ربات تلگرام نمی‌تواند ربات دیگری را خودش به گروه اضافه کند؛ "
    "این کار را باید با اکانت خودت و با دسترسی ادمین گروه انجام بدهی."
)

GUIDE_TEXT = (
    "📘 راهنمای همکاری\n\n"
    "۱) لینک گروهی که می‌گیری را باز کن. اگر لینک دعوت نداشت، همان شناسهٔ گروه را "
    "در تلگرام جست‌وجو کن (معمولاً از قبل عضو آن هستی).\n"
    "۲) اگر عضو نبودی، از لینک/شناسه عضو شو. برای عضو کردن بقیه و ساختن لینک دعوت "
    "باید ادمین گروه باشی.\n"
    "۳) ربات‌هایی که نامشان در وظیفه آمده را با نام کاربری (@...) جست‌وجو و به گروه "
    "اضافه کن. دکمهٔ «افزودن» زیر همین وظیفه، پروفایل ربات را باز می‌کند.\n"
    "۴) برای اینکه مجموعه بتواند در گروه پست بگذارد، بهتر است همان ربات را ادمین کنی؛ "
    "حداقلِ لازم برای تأیید، حضور ربات در گروه است.\n"
    "۵) دکمهٔ «انجام شد، بررسی کن» را بزن. سیستم با Bot API بررسی می‌کند که هر دو ربات "
    "واقعاً در گروه هستند؛ اگر یکی نبود، وظیفه باز می‌ماند و می‌توانی دوباره تلاش کنی.\n\n"
    "چرا خودکار نیست؟ چون تلگرام اجازه نمی‌دهد رباتی ربات دیگر را اضافه کند و "
    "عضویت هم فقط با حساب انسانی و دسترسی ادمین ممکن است.\n\n"
    "دکمه‌های گزارش:\n"
    "• «این گروه ربات نمی‌پذیرد» — گروه از صف بیرون می‌رود و به مدیر گزارش می‌شود.\n"
    "• «لینک گروه مشکل دارد» — لینک/شناسه را برای اصلاح علامت می‌زند.\n"
    "• «مدیر اجازهٔ افزودن نمی‌دهد» — همان گروه برای بررسی می‌ماند، نه برای تو.\n"
    "• «رد کردن مأموریت» — گروه به نفر دیگری می‌رسد و تو وظیفهٔ تازه می‌گیری."
)

CONTACT_TEXT = (
    "✉️ ارتباط با مدیریت\n\n"
    f"برای هماهنگی، امتیاز یا هر مشکلی به {SUPPORT_HANDLE} پیام بده."
)

# One label per report reason; the callback and the service share these values.
REPORT_REASON_LABELS_FA: dict[str, str] = {
    "refuses_bots": "این گروه ربات نمی‌پذیرد",
    "bad_link": "لینک گروه مشکل دارد",
    "admin_denied": "مدیر اجازهٔ افزودن نمی‌دهد",
    "other": "مشکل دیگر",
}


def _labelled(task: dict[str, Any]) -> str:
    title = str(task.get("title") or "").strip()
    external_id = str(task.get("external_id") or "").strip()
    return title or external_id


def group_link_line(task: dict[str, Any]) -> str:
    link = str(task.get("invite_link") or "").strip()
    if link:
        return f"🔗 لینک گروه: {link}"
    external_id = str(task.get("external_id") or "").strip()
    if external_id.startswith("@"):
        return f"🔗 لینک گروه: https://t.me/{external_id[1:]}"
    if external_id:
        return f"🔗 شناسهٔ گروه: {external_id} (لینک دعوت ثبت نشده؛ در تلگرام جست‌وجو کن)"
    return "🔗 لینک گروه ثبت نشده است"


def group_url(task: dict[str, Any]) -> str:
    """A real tappable link, or an empty string when the row has none."""
    link = str(task.get("invite_link") or "").strip()
    if link.startswith("http"):
        return link
    external_id = str(task.get("external_id") or "").strip()
    if external_id.startswith("@") and len(external_id) > 1:
        return f"https://t.me/{external_id[1:]}"
    if external_id.lstrip("-").isdigit():
        return f"https://t.me/c/{str(external_id).lstrip('-')}"
    return ""


def bot_url(bot: dict[str, Any]) -> str:
    username = str(bot.get("username") or "").strip().lstrip("@")
    return f"https://t.me/{username}" if username else ""


def progress_line(task: dict[str, Any]) -> str:
    """«۲ از ۳ ربات تأیید شد» — counted from the stored cells, never guessed."""
    bots = task.get("bots") or []
    total = len(bots)
    done = sum(1 for bot in bots if str(bot.get("presence") or "") == "verified")
    return f"📊 پیشرفت: {done} از {total} ربات تأیید شد"


def _back_row(label: str = "🔙 بازگشت") -> list[dict[str, Any]]:
    return [{"text": label, "callback_data": "co:back"}]


def welcome_view(*, is_admin: bool = False) -> tuple[str, dict[str, Any]]:
    rows: list[list[dict[str, Any]]] = [
        [{"text": "➕ افزودن ربات‌ها به گروه‌ها", "callback_data": "co:start"}],
        [
            {"text": "📊 وضعیت همکاری من", "callback_data": "co:status"},
            {"text": "🏆 رتبه‌بندی همکاران", "callback_data": "co:rank"},
        ],
        [
            {"text": "🗂 تاریخچهٔ همکاری", "callback_data": "co:history"},
            {"text": "📘 راهنمای همکاری", "callback_data": "co:guide"},
        ],
        [{"text": "✉️ ارتباط با مدیریت", "callback_data": "co:contact"}],
    ]
    if is_admin:
        rows.append(
            [
                {"text": "🚩 گزارش‌های همکاران", "callback_data": "co:reports"},
                {"text": "🔧 گروه‌های نیازمند اصلاح", "callback_data": "co:fix"},
            ]
        )
    rows.append(_back_row())
    return WELCOME_TEXT, {"inline_keyboard": rows}


def guide_view() -> tuple[str, dict[str, Any]]:
    return GUIDE_TEXT, {
        "inline_keyboard": [
            [{"text": "➕ گرفتن گروه", "callback_data": "co:start"}],
            [{"text": "📊 وضعیت همکاری من", "callback_data": "co:status"}],
            _back_row(),
        ]
    }


def contact_view() -> tuple[str, dict[str, Any]]:
    rows: list[list[dict[str, Any]]] = []
    if SUPPORT_URL:
        rows.append([{"text": f"✉️ پیام به مدیریت ({SUPPORT_HANDLE})", "url": SUPPORT_URL}])
    rows.append(_back_row())
    return CONTACT_TEXT, {"inline_keyboard": rows}


def no_task_view(stats: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    stats = stats or {}
    remaining = int(stats.get("remaining") or 0)
    text = "✅ فعلاً گروه آزادی برای تخصیص نمانده است."
    if remaining:
        text += (
            f"\n{remaining} گروه در حال انجام یا نیازمند بررسی است؛ "
            "به‌محض آزاد شدن، از همین‌جا وظیفه می‌گیری."
        )
    text += (
        "\n\nهر وقت گروه جدیدی اضافه شود، همین دکمه وظیفهٔ تازه می‌دهد."
    )
    return text, {
        "inline_keyboard": [
            [{"text": "🔄 گرفتن وظیفهٔ تازه", "callback_data": "co:start"}],
            [{"text": "🗂 تاریخچهٔ همکاری", "callback_data": "co:history"}],
            _back_row(),
        ]
    }


def waiting_view(task: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A task is already open: never hand a second group to the same person.

    The open mission is shown in full (link, bots, progress, buttons) so the
    volunteer never has to hunt for a previous message.
    """
    body, markup = task_view(task)
    text = (
        "⏳ یک وظیفهٔ باز داری. اول همان را تمام کن.\n\n"
        f"{body}\n\n"
        "اگر در این گروه نمی‌توانی ربات‌ها را اضافه کنی، یکی از دکمه‌های گزارش را بزن."
    )
    return text, markup


def cooldown_view(seconds: int) -> tuple[str, dict[str, Any]]:
    return (
        f"⏱ کمی صبر کن؛ درخواست بعدی بعد از {max(1, int(seconds))} ثانیه ممکن است.",
        {"inline_keyboard": [[{"text": "🔁 تلاش دوباره", "callback_data": "co:start"}]]},
    )


def no_bots_view() -> tuple[str, dict[str, Any]]:
    return (
        "⚙️ هنوز ربات فعالی برای این همکاری ثبت نشده است؛ به مدیر اطلاع بده.",
        {"inline_keyboard": [_back_row("🔙 منوی همکاری")]},
    )


def task_keyboard(task: dict[str, Any]) -> dict[str, Any]:
    """Five mission actions, each with its own callback and its own effect."""
    task_id = int(task.get("id") or 0)
    rows: list[list[dict[str, Any]]] = []
    link = group_url(task)
    if link:
        rows.append([{"text": "🔗 باز کردن گروه", "url": link}])
    for bot in task.get("bots") or []:
        url = bot_url(bot)
        username = str(bot.get("username") or "").strip()
        if url and username:
            rows.append([{"text": f"➕ افزودن @{username}", "url": url}])
    rows.append(
        [{"text": "✅ انجام شد، بررسی کن", "callback_data": f"co:ok:{task_id}"}]
    )
    rows.append(
        [
            {"text": "🚫 این گروه ربات نمی‌پذیرد", "callback_data": f"co:reject:{task_id}"},
        ]
    )
    rows.append(
        [
            {"text": "🔗 لینک گروه مشکل دارد", "callback_data": f"co:badlink:{task_id}"},
            {"text": "⛔ مدیر اجازهٔ افزودن نمی‌دهد", "callback_data": f"co:denied:{task_id}"},
        ]
    )
    rows.append(
        [{"text": "⏭ رد کردن مأموریت", "callback_data": f"co:skip:{task_id}"}]
    )
    rows.append(_back_row())
    return {"inline_keyboard": rows}


def task_view(task: dict[str, Any], *, helper_label: str = "") -> tuple[str, dict[str, Any]]:
    """One group, the link, the exact bots, and how far the check has got."""
    bots = task.get("bots") or []
    lines = ["🤝 وظیفهٔ همکاری", ""]
    if helper_label:
        lines.append(f"همکار: {helper_label}")
    lines.append(f"📍 گروه: {_labelled(task)}")
    lines.append(group_link_line(task))
    lines.append(progress_line(task))
    lines.append("")
    if bots:
        lines.append(f"🤖 این {len(bots)} ربات را به گروه اضافه کن:")
        for bot in bots:
            username = str(bot.get("username") or "").strip()
            name = f"@{username}" if username else f"ربات #{bot.get('id')}"
            mark = "✅" if str(bot.get("presence") or "") == "verified" else "▫️"
            lines.append(f"   {mark} {name}")
        lines.append("")
        lines.append(
            "بعد از اضافه‌کردن همهٔ ربات‌ها، «انجام شد، بررسی کن» را بزن تا سیستم "
            "با Bot API بررسی کند."
        )
    else:
        lines.append("رباتی برای اضافه‌کردن در این گروه نمانده است.")
    deadline = task.get("deadline_at")
    if deadline:
        lines.append("")
        lines.append(f"⏳ مهلت انجام: {deadline}")
    return "\n".join(lines), task_keyboard(task)


def _status_line(item: dict[str, Any]) -> str:
    username = str(item.get("username") or "").strip()
    name = f"@{username}" if username else "ربات"
    status = str(item.get("status") or "")
    error = str(item.get("error") or "").strip()
    if status == "verified":
        return f"   ✅ {name}"
    if status == "missing":
        return f"   ❌ {name} — در گروه دیده نشد"
    return f"   ⚠️ {name} — {error or 'وضعیت نامشخص (خطای API)'}"


def result_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Answer to «انجام شد، بررسی کن»: the real verdict, plus what is missing."""
    task = outcome.get("task") or {}
    title = _labelled(task) or "این گروه"
    next_task = outcome.get("next_task")
    if outcome.get("state") == "verified":
        lines = [f"✅ تأیید شد؛ ربات‌های وظیفه در «{title}» حضور دارند.", ""]
        if outcome.get("group_completed"):
            lines.append("🎉 این گروه کامل شد: همهٔ ربات‌های فعال مجموعه در آن هستند.")
            lines.append("")
        if next_task:
            text, markup = task_view(next_task)
            lines.append("وظیفهٔ بعدی:")
            lines.append("")
            lines.append(text)
            return "\n".join(lines), markup
        text, markup = no_task_view()
        lines.append(text)
        return "\n".join(lines), markup
    if outcome.get("state") == "closed":
        return (
            "این وظیفه قبلاً بسته شده است.",
            {"inline_keyboard": [[{"text": "📋 وظایف من", "callback_data": "co:tasks"}]]},
        )
    pending = outcome.get("pending") or []
    lines = [f"⚠️ هنوز تأیید نشد: «{title}»", ""]
    for item in pending:
        lines.append(_status_line(item))
    if not outcome.get("checked"):
        lines.append("")
        lines.append(
            "بررسی خودکار الان ممکن نشد (خطای API)؛ وظیفه برای بررسی مدیر ثبت شد. "
            "می‌توانی دوباره «انجام شد، بررسی کن» را بزنی."
        )
    else:
        lines.append("")
        lines.append("ربات‌های علامت‌خورده را اضافه/ادمین کن و دوباره بررسی کن.")
    task_id = int(task.get("id") or 0)
    keyboard = {
        "inline_keyboard": [
            [{"text": "🔎 بررسی دوباره", "callback_data": f"co:ok:{task_id}"}],
            [{"text": "⏭ رد کردن مأموریت", "callback_data": f"co:skip:{task_id}"}],
            [{"text": "📘 راهنما", "callback_data": "co:guide"}],
            _back_row(),
        ]
    }
    return "\n".join(lines), keyboard


def rejected_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Compat: the volunteer said the group refuses the bot."""
    title = str(outcome.get("rejected") or "این گروه")
    lines = [f"🚫 «{title}» از فهرست خارج شد و دیگر به کسی داده نمی‌شود.", ""]
    next_task = outcome.get("task")
    if next_task:
        text, markup = task_view(next_task)
        lines.append("وظیفهٔ بعدی:")
        lines.append("")
        lines.append(text)
        return "\n".join(lines), markup
    text, markup = no_task_view()
    lines.append(text)
    return "\n".join(lines), markup


def report_result_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Answer to one of the three report buttons, or to «رد کردن مأموریت»."""
    state = str(outcome.get("state") or "")
    title = str(outcome.get("title") or "").strip()
    label = str(outcome.get("label") or "").strip()
    if state == "reported":
        text = (
            f"✅ گزارش ثبت شد: {label}"
            + (f"\nگروه: {title}" if title else "")
            + "\n\nگروه از صف بیرون رفت و برای بررسی به مدیر رفت. "
            "گزارش تو گروه را برای همیشه غیرفعال نمی‌کند.\n"
            "می‌توانی همین حالا وظیفهٔ بعدی را بگیری."
        )
    elif state == "duplicate":
        text = (
            "این گزارش قبلاً برای همین مأموریت ثبت شده است و در صف بررسی مدیر است."
        )
    elif state == "skipped":
        text = (
            "⏭ مأموریت رد شد و گروه به نفر دیگری می‌رسد."
        )
    elif state == "closed":
        text = "این وظیفه قبلاً بسته شده است."
    else:
        text = "گزارش ثبت نشد."
    return text, {
        "inline_keyboard": [
            [{"text": "➕ گرفتن وظیفهٔ بعدی", "callback_data": "co:start"}],
            [{"text": "📊 وضعیت همکاری من", "callback_data": "co:status"}],
            _back_row(),
        ]
    }


def history_view(rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    if not rows:
        return (
            "🗂 تاریخچهٔ همکاری من\n\nهنوز وظیفهٔ تکمیل‌شده‌ای نداری.\n\n"
            "با «افزودن ربات‌ها به گروه‌ها» اولین گروه را بگیر.",
            {"inline_keyboard": [[{"text": "➕ گرفتن گروه", "callback_data": "co:start"}]]},
        )
    lines = [f"🗂 تاریخچهٔ همکاری من ({len(rows)})", ""]
    for index, row in enumerate(rows[:20], start=1):
        when = row.get("finished_at") or ""
        lines.append(f"{index}) {_labelled(row)} — {when}")
    return "\n".join(lines), {
        "inline_keyboard": [
            [{"text": "➕ گرفتن وظیفهٔ تازه", "callback_data": "co:start"}],
            [{"text": "📊 وضعیت همکاری من", "callback_data": "co:status"}],
            _back_row(),
        ]
    }


def status_view(profile: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The volunteer's own numbers, all counted from ``coop_*`` rows."""
    if not profile.get("registered"):
        return (
            "هنوز در سیستم همکاری ثبت نشده‌ای.\n\n"
            "با «افزودن ربات‌ها به گروه‌ها» ثبت می‌شوی و اولین گروه را می‌گیری.",
            {"inline_keyboard": [[{"text": "➕ گرفتن گروه", "callback_data": "co:start"}]]},
        )
    name = str(profile.get("full_name") or "").strip()
    username = str(profile.get("username") or "").strip()
    who = name or (f"@{username}" if username else "همکار")
    lines = [
        "📊 وضعیت همکاری من",
        "",
        f"👤 {who}",
        f"✅ مأموریت تأییدشده: {int(profile.get('completed') or 0)}",
        f"📋 وظیفهٔ باز: {int(profile.get('open_tasks') or 0)}",
        f"🚩 گزارش‌های ثبت‌شده: {int(profile.get('reports') or 0)}",
        f"⭐ امتیاز: {int(profile.get('points') or 0)} (سطح {int(profile.get('level') or 1)})",
        f"🏅 رتبه: {int(profile.get('rank') or 0)} از {int(profile.get('helpers') or 0)}",
        "",
        "امتیاز فقط از مأموریت‌هایی می‌آید که Bot API عضویت را تأیید کرده است.",
    ]
    if profile.get("blocked"):
        lines.append("")
        lines.append("⛔ وضعیت: مسدود — با مدیریت تماس بگیر.")
    return "\n".join(lines), {
        "inline_keyboard": [
            [{"text": "➕ گرفتن وظیفه", "callback_data": "co:start"}],
            [{"text": "🏆 رتبه‌بندی", "callback_data": "co:rank"}],
            _back_row(),
        ]
    }


def rank_view(rows: list[dict[str, Any]], *, me_id: str = "") -> tuple[str, dict[str, Any]]:
    if not rows:
        return (
            "🏆 رتبه‌بندی همکاران\n\nهنوز هیچ همکاری مأموریت تأییدشده ندارد.",
            {"inline_keyboard": [[{"text": "➕ گرفتن گروه", "callback_data": "co:start"}]]},
        )
    lines = ["🏆 رتبه‌بندی همکاران", ""]
    for index, row in enumerate(rows, start=1):
        name = str(row.get("label") or "همکار")
        marker = " ⬅️ شما" if me_id and str(row.get("telegram_user_id")) == me_id else ""
        lines.append(
            f"{index}) {name} — {int(row.get('completed') or 0)} مأموریت، "
            f"{int(row.get('points') or 0)} امتیاز{marker}"
        )
    lines.append("")
    lines.append("رتبه فقط از مأموریت‌های تأییدشده ساخته می‌شود، نه از تعداد کلیک.")
    return "\n".join(lines), {
        "inline_keyboard": [
            [{"text": "📊 وضعیت همکاری من", "callback_data": "co:status"}],
            [{"text": "➕ گرفتن وظیفه", "callback_data": "co:start"}],
            _back_row(),
        ]
    }


def fix_list_view(rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Groups nobody can check because they carry no usable identifier."""
    if not rows:
        return (
            "✅ گروهی در صف «نیازمند اصلاح» نیست.",
            {"inline_keyboard": [[{"text": "⬅️ بازگشت به منو", "callback_data": "co:back"}]]},
        )
    lines = [f"🔧 گروه‌های نیازمند اصلاح ({len(rows)})", ""]
    lines.append(
        "این گروه‌ها نه «@نام» دارند نه آیدی عددی، پس هیچ رباتی نمی‌تواند "
        "عضویتش را بررسی کند و مأموریت نمی‌گیرند."
    )
    lines.append("")
    keyboard: list[list[dict[str, Any]]] = []
    for row in rows:
        group_id = int(row.get("id") or 0)
        title = str(row.get("title") or row.get("external_id") or "گروه")
        lines.append(f"#{group_id} — {title} (نوع: {row.get('id_kind') or 'unknown'})")
        keyboard.append(
            [
                {
                    "text": f"✏️ اصلاح #{group_id}",
                    "callback_data": f"co:fixone:{group_id}",
                }
            ]
        )
    keyboard.append([{"text": "⬅️ بازگشت به منو", "callback_data": "co:back"}])
    return "\n".join(lines), {"inline_keyboard": keyboard}


def fix_prompt_view(group_id: int) -> tuple[str, dict[str, Any]]:
    text = (
        f"✏️ شناسهٔ تازهٔ گروه #{int(group_id)} را بفرست.\n\n"
        "یکی از این‌ها کار می‌کند:\n"
        "• @نام گروه (ربات باید در آن باشد)\n"
        "• لینک عمومی مثل https://t.me/groupname\n"
        "• آیدی عددی مثل -1001234567890\n\n"
        "لینک دعوت خصوصی (t.me/+…) فقط لینک را ثبت می‌کند و گروه تا وقتی "
        "«@نام» یا آیدی نداشته باشد بررسی‌شدنی نیست."
    )
    return text, {
        "inline_keyboard": [
            [{"text": "⬅️ بازگشت", "callback_data": "co:fix"}],
        ]
    }


def fix_result_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    group = outcome.get("group") or {}
    title = str(group.get("title") or group.get("external_id") or "گروه")
    keyboard = {
        "inline_keyboard": [
            [{"text": "🔧 فهرست اصلاح", "callback_data": "co:fix"}],
            [{"text": "⬅️ بازگشت به منو", "callback_data": "co:back"}],
        ]
    }
    if outcome.get("state") == "fixed":
        text = (
            f"✅ «{title}» حالا قابل بررسی است (نوع: {outcome.get('id_kind')}).\n"
            "در اسکن بعدی، عضویت ربات‌ها با Bot API سنجیده می‌شود."
        )
        return text, keyboard
    text = (
        f"⚠️ «{title}» لینک دعوت گرفت، اما هنوز «@نام» یا آیدی عددی ندارد؛ "
        "تا آن موقع مأموریت نمی‌گیرد."
    )
    return text, keyboard


def reports_view(rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """The owner's review queue (phase 3). Empty is an honest answer."""
    if not rows:
        return (
            "🚩 هیچ گزارش بازی در صف بررسی نیست.",
            {"inline_keyboard": [[{"text": "⬅️ بازگشت به منو", "callback_data": "co:back"}]]},
        )
    lines = [f"🚩 گزارش‌های همکاران در صف بررسی ({len(rows)})", ""]
    keyboard: list[list[dict[str, Any]]] = []
    for row in rows:
        label = str(row.get("reason_fa") or row.get("reason") or "")
        title = str(row.get("title") or "گروه نامشخص")
        when = str(row.get("created_at") or "")
        who = str(row.get("helper") or "همکار")
        lines.append(f"#{int(row.get('id') or 0)} — {title}")
        lines.append(f"   دلیل: {label} | همکار: {who} | {when}")
        if row.get("note"):
            lines.append(f"   یادداشت: {row['note']}")
        lines.append("")
        report_id = int(row.get("id") or 0)
        keyboard.append(
            [
                {"text": f"✅ پذیرفتن #{report_id}", "callback_data": f"co:accept:{report_id}"},
                {"text": f"↩️ رد #{report_id}", "callback_data": f"co:dismiss:{report_id}"},
            ]
        )
    keyboard.append([{"text": "⬅️ بازگشت به منو", "callback_data": "co:back"}])
    return "\n".join(lines), {"inline_keyboard": keyboard}
