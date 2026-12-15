"""Persian views of the cooperation flow (messages + inline keyboards).

Pure functions: no database, no network. Both the manager bot and every sub-bot
render the same texts, so one volunteer sees one consistent flow.
"""

from __future__ import annotations

from typing import Any

from ..branding import SUPPORT_HANDLE, SUPPORT_URL

WELCOME_TEXT = (
    "🤝 همکاری با ما\n\n"
    "می‌تونی با اضافه‌کردن ربات‌های مجموعه به گروه‌های تلگرامی به ما کمک کنی.\n"
    "در هر مرحله یک گروه به تو می‌دهیم و می‌گوید کدام ربات‌ها را باید به آن اضافه کنی.\n"
    "بعد از اینکه اضافه کردی و دکمهٔ «انجام شد» را زدی، خودِ سیستم عضویت را بررسی می‌کند؛ "
    "اگر تأیید شد، وظیفهٔ بعدی همین‌جا می‌آید.\n\n"
    "اگر در یک گروه نتوانستی ربات را اضافه کنی، «وظیفهٔ بعدی» را بزن.\n\n"
    "یک نکتهٔ مهم و واقعی: ربات تلگرام نمی‌تواند ربات دیگری را خودش به گروه اضافه کند؛ "
    "این کار را باید با اکانت خودت و با دسترسی ادمین گروه انجام بدهی."
)

GUIDE_TEXT = (
    "📘 راهنمای همکاری\n\n"
    "۱) لینک گروهی که می‌گیری را باز کن و عضو آن شو.\n"
    "۲) ربات‌های ما را از روی نام کاربری‌شان (@...) پیدا کن و به گروه اضافه کن. "
    "فقط عضو کردن کافی است؛ ادمین کردن لازم نیست.\n"
    "۳) دکمهٔ «ربات‌ها را اضافه کردم، چک کن» را بزن. سیستم با Bot API بررسی می‌کند "
    "که ربات‌ها واقعاً در گروه هستند. اگر یکی نبود، همان لینک دوباره نشان داده "
    "می‌شود و می‌نویسد کدام ربات مانده است.\n"
    "۴) اگر گروه را نمی‌توانی اضافه کنی، «گروه بعدی» را بزن تا گروه دیگری بگیری.\n"
    "اگر گروه اصلاً ربات را قبول نمی‌کند، «این گروه ربات را قبول نمی‌کند» را بزن تا "
    "گروه برای همیشه از فهرست خارج شود.\n"
    "۵) هر وقت خواستی کار را تمام کنی، «تمام شد» را بزن.\n\n"
    "چرا خودکار نیست؟ چون تلگرام اجازه نمی‌دهد رباتی ربات دیگر را اضافه کند؛ "
    "اضافه کردن فقط با حساب انسانی و دسترسی ادمین گروه ممکن است."
)

# One group per message, and the same two bots in every group.
FINISH_LABEL = "🏁 تمام شد"
CHECK_LABEL = "✅ ربات‌ها را اضافه کردم، چک کن"
NEXT_LABEL = "⏭ گروه بعدی"
REJECT_LABEL = "🚫 این گروه ربات را قبول نمی‌کند"

CONTACT_TEXT = (
    "✉️ ارتباط با مدیریت\n\n"
    f"برای هماهنگی، جایزه یا هر مشکلی به {SUPPORT_HANDLE} پیام بده."
)


def _labelled(task: dict[str, Any]) -> str:
    title = str(task.get("title") or "").strip()
    external_id = str(task.get("external_id") or "").strip()
    return title or external_id


def group_link_line(task: dict[str, Any]) -> str:
    """One public link per group; a numeric-only group has no link to hand out.

    ``invite_link`` holds ``https://t.me/<username>`` for the cooperation
    campaign. A group without a public username never gets its numeric id
    printed as a "link": the volunteer is told to ask the group admin instead.
    """
    link = str(task.get("invite_link") or "").strip()
    if link.startswith("https://t.me/"):
        return f"🔗 لینک گروه: {link}"
    external_id = str(task.get("external_id") or "").strip()
    if external_id.startswith("@"):
        return f"🔗 لینک گروه: https://t.me/{external_id[1:]}"
    if link:
        return f"🔗 لینک گروه: {link}"
    return (
        "🔗 این گروه لینک عمومی ندارد. از ادمین گروه بخواه ربات‌ها را خودش "
        "اضافه کند، یا «گروه بعدی» را بزن."
    )


def bot_line(bot: dict[str, Any]) -> str:
    """Display name and @username of one bot, exactly as getMe returned them."""
    name = str(bot.get("title") or "").strip()
    username = str(bot.get("username") or "").strip().lstrip("@")
    if name and username:
        return f"{name} — @{username}"
    if username:
        return f"@{username}"
    if name:
        return name
    return f"ربات #{bot.get('id')}"


def bots_block(bots: list[dict[str, Any]]) -> list[str]:
    if not bots:
        return ["🤖 ربات‌های ما هنوز ثبت نشده‌اند؛ به مدیر اطلاع بده."]
    lines = ["🤖 ربات‌های ما:"]
    for bot in bots:
        lines.append(f"   • {bot_line(bot)}")
    return lines


def welcome_view() -> tuple[str, dict[str, Any]]:
    keyboard = {
        "inline_keyboard": [
            [{"text": "🚀 شروع همکاری", "callback_data": "co:start"}],
            [
                {"text": "📋 وظایف من", "callback_data": "co:tasks"},
                {"text": "✅ وظایف تکمیل‌شده من", "callback_data": "co:history"},
            ],
            [
                {"text": "📘 راهنمای همکاری", "callback_data": "co:guide"},
                {"text": "✉️ ارتباط با مدیریت", "callback_data": "co:contact"},
            ],
        ]
    }
    return WELCOME_TEXT, keyboard


def guide_view(bots: list[dict[str, Any]] | None = None) -> tuple[str, dict[str, Any]]:
    lines = [GUIDE_TEXT, ""]
    lines += bots_block(list(bots or []))
    return "\n".join(lines), {
        "inline_keyboard": [
            [{"text": "🚀 شروع همکاری", "callback_data": "co:start"}],
            [{"text": "📋 وظایف من", "callback_data": "co:tasks"}],
        ]
    }


def contact_view() -> tuple[str, dict[str, Any]]:
    rows: list[list[dict[str, Any]]] = []
    if SUPPORT_URL:
        rows.append([{"text": f"✉️ پیام به مدیریت ({SUPPORT_HANDLE})", "url": SUPPORT_URL}])
    rows.append([{"text": "🔙 بازگشت", "callback_data": "co:menu"}])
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
        "\n\nاگر همکاری را کامل کردی، از مدیر بخواه پاداش/تخفیفت را ثبت کند.\n"
        "هر وقت گروه جدیدی اضافه شود، همین دکمه وظیفهٔ تازه می‌دهد."
    )
    return text, {
        "inline_keyboard": [
            [{"text": "🔄 گرفتن وظیفهٔ تازه", "callback_data": "co:start"}],
            [{"text": "✅ وظایف تکمیل‌شده من", "callback_data": "co:history"}],
        ]
    }


def waiting_view(task: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A task is already open: never hand a second group to the same person."""
    text = (
        "⏳ یک وظیفهٔ باز داری. اول همان را تمام کن.\n\n"
        f"گروه: {_labelled(task)}\n"
        f"{group_link_line(task)}\n\n"
        "اگر در این گروه نمی‌توانی ربات‌ها را اضافه کنی، دکمهٔ «وظیفهٔ بعدی» را بزن."
    )
    return text, task_keyboard(task)


def cooldown_view(seconds: int) -> tuple[str, dict[str, Any]]:
    return (
        f"⏱ کمی صبر کن؛ درخواست بعدی بعد از {max(1, int(seconds))} ثانیه ممکن است.",
        {"inline_keyboard": [[{"text": "🔁 تلاش دوباره", "callback_data": "co:start"}]]},
    )


def no_bots_view() -> tuple[str, dict[str, Any]]:
    return (
        "⚙️ هنوز ربات فعالی برای این همکاری ثبت نشده است؛ به مدیر اطلاع بده.",
        {"inline_keyboard": [[{"text": "🔙 منوی همکاری", "callback_data": "co:menu"}]]},
    )


def task_keyboard(task: dict[str, Any]) -> dict[str, Any]:
    task_id = int(task.get("id") or 0)
    return {
        "inline_keyboard": [
            [{"text": CHECK_LABEL, "callback_data": f"co:ok:{task_id}"}],
            [
                {"text": FINISH_LABEL, "callback_data": "co:finish"},
                {"text": NEXT_LABEL, "callback_data": "co:next"},
            ],
            [{"text": REJECT_LABEL, "callback_data": f"co:reject:{task_id}"}],
            [
                {"text": "📘 راهنما", "callback_data": "co:guide"},
                {"text": "📋 وظایف من", "callback_data": "co:tasks"},
            ],
        ]
    }


def task_view(task: dict[str, Any], *, helper_label: str = "") -> tuple[str, dict[str, Any]]:
    """One group, its public link, and the exact bots to add (never two links)."""
    bots = list(task.get("bots") or [])
    lines = ["🤝 وظیفهٔ همکاری", ""]
    if helper_label:
        lines.append(f"همکار: {helper_label}")
    lines.append(f"📍 گروه: {_labelled(task)}")
    lines.append(group_link_line(task))
    lines.append("")
    if bots:
        lines += bots_block(bots)
        lines.append("")
        lines.append("این ربات‌ها را به گروه اضافه کن. فقط عضو کافی است، ادمین لازم نیست.")
        lines.append(f"بعد دکمهٔ «{CHECK_LABEL}» را بزن.")
    else:
        lines.append("رباتی برای اضافه‌کردن در این گروه نمانده است.")
    deadline = task.get("deadline_at")
    if deadline:
        lines.append("")
        lines.append(f"⏳ مهلت انجام: {deadline}")
    return "\n".join(lines), task_keyboard(task)


def _status_line(item: dict[str, Any]) -> str:
    username = str(item.get("username") or "").strip()
    label = bot_line(item) if (item.get("title") or username) else "ربات"
    name = f"@{username}" if username and not item.get("title") else label
    status = str(item.get("status") or "")
    error = str(item.get("error") or "").strip()
    if status == "verified":
        return f"   ✅ {name}"
    if status == "missing":
        return f"   ❌ {name} — در گروه دیده نشد"
    return f"   ⚠️ {name} — {error or 'وضعیت نامشخص'}"


def result_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Answer to «چک کن»: verified + next task, or the same link and what is left."""
    task = outcome.get("task") or {}
    title = _labelled(task) or "این گروه"
    next_task = outcome.get("next_task")
    if outcome.get("state") == "verified":
        lines = [f"✅ تأیید شد؛ ربات‌های ما داخل «{title}» هستند.", ""]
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
    lines = [f"⚠️ هنوز تأیید نشد: «{title}»", "", group_link_line(task), ""]
    for item in pending:
        lines.append(_status_line(item))
    present = [
        str(bot.get("username") or "").strip() for bot in (task.get("bots") or [])
    ]
    missing = [
        str(item.get("username") or "").strip() for item in pending
        if str(item.get("status") or "") == "missing"
    ]
    if missing and len(present) > len(missing):
        done = [name for name in present if name and name not in missing]
        if done:
            lines.insert(
                3,
                "فقط بخشی از ربات‌ها اضافه شده: " + "، ".join(f"@{name}" for name in done),
            )
    if not outcome.get("checked"):
        lines.append("")
        lines.append(
            "بررسی خودکار الان ممکن نشد؛ وظیفه برای بررسی مدیر ثبت شد. "
            "می‌توانی دوباره «چک کن» را بزنی."
        )
    else:
        lines.append("")
        lines.append("ربات‌های ❌ را اضافه کن و دوباره «چک کن» را بزن.")
    task_id = int(task.get("id") or 0)
    keyboard = {
        "inline_keyboard": [
            [{"text": "🔎 چک کن دوباره", "callback_data": f"co:ok:{task_id}"}],
            [
                {"text": FINISH_LABEL, "callback_data": "co:finish"},
                {"text": NEXT_LABEL, "callback_data": "co:next"},
            ],
            [{"text": REJECT_LABEL, "callback_data": f"co:reject:{task_id}"}],
            [{"text": "📘 راهنما", "callback_data": "co:guide"}],
        ]
    }
    return "\n".join(lines), keyboard


def rejected_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The volunteer said the group refuses the bot: it leaves every queue."""
    title = str(outcome.get("rejected") or "این گروه")
    lines = [
        f"🚫 «{title}» از فهرست خارج شد و دیگر به کسی داده نمی‌شود.",
        "",
    ]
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


def finished_view(done: int = 0, released: int = 0) -> tuple[str, dict[str, Any]]:
    """The volunteer pressed «تمام شد»: the flow is closed, links stop coming."""
    lines = [
        "🏁 جریان همکاری بسته شد. دیگر لینکی فرستاده نمی‌شود.",
        "",
        f"✅ گروه‌هایی که تأیید شدند: {max(0, int(done))}",
    ]
    if released:
        lines.append(f"↩️ گروه‌هایی که باز گذاشتی به فهرست برگشت: {int(released)}")
    lines += [
        "",
        "ممنون که کمک کردی ❤️ اگر بعداً خواستی ادامه بدهی، از همین منو «شروع همکاری» را بزن.",
    ]
    return "\n".join(lines), {
        "inline_keyboard": [
            [{"text": "🚀 شروع دوباره", "callback_data": "co:start"}],
            [{"text": "📋 وظایف من", "callback_data": "co:tasks"}],
        ]
    }


def history_view(rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    if not rows:
        return (
            "هنوز وظیفهٔ تکمیل‌شده‌ای نداری.\n\nبا «شروع همکاری» اولین گروه را بگیر.",
            {"inline_keyboard": [[{"text": "🚀 شروع همکاری", "callback_data": "co:start"}]]},
        )
    lines = [f"✅ وظایف تکمیل‌شدهٔ من ({len(rows)})", ""]
    for index, row in enumerate(rows[:20], start=1):
        when = row.get("finished_at") or ""
        lines.append(f"{index}) {_labelled(row)} — {when}")
    return "\n".join(lines), {
        "inline_keyboard": [
            [{"text": "🚀 گرفتن وظیفهٔ تازه", "callback_data": "co:start"}],
            [{"text": "📋 وظایف من", "callback_data": "co:tasks"}],
        ]
    }
