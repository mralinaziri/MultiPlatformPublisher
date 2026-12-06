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
    "۱) لینک گروهی که می‌گیری را باز کن. اگر لینک دعوت نداشت، همان شناسهٔ گروه را "
    "در تلگرام جست‌وجو کن (معمولاً از قبل عضو آن هستی).\n"
    "۲) اگر عضو نبودی، از لینک/شناسه عضو شو. برای عضو کردن بقیه و ساختن لینک دعوت "
    "باید ادمین گروه باشی.\n"
    "۳) ربات‌هایی که نامشان در وظیفه آمده را با نام کاربری (@...) جست‌وجو و به گروه "
    "اضافه کن. اگر گروه لینک دعوت اختصاصی دارد، ربات را با همان لینک اضافه کن.\n"
    "۴) برای اینکه مجموعه بتواند در گروه پست بگذارد، بهتر است همان ربات را ادمین کنی؛ "
    "حداقلِ لازم برای تأیید، حضور ربات در گروه است.\n"
    "۵) دکمهٔ «انجام شد» را بزن. سیستم با Bot API بررسی می‌کند که هر دو ربات واقعاً "
    "در گروه هستند؛ اگر یکی نبود، وظیفه باز می‌ماند و می‌توانی دوباره تلاش کنی.\n\n"
    "چرا خودکار نیست؟ چون تلگرام اجازه نمی‌دهد رباتی ربات دیگر را اضافه کند و "
    "عضویت هم فقط با حساب انسانی و دسترسی ادمین ممکن است."
)

CONTACT_TEXT = (
    "✉️ ارتباط با مدیریت\n\n"
    f"برای هماهنگی، جایزه یا هر مشکلی به {SUPPORT_HANDLE} پیام بده."
)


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


def guide_view() -> tuple[str, dict[str, Any]]:
    return GUIDE_TEXT, {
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
            [
                {"text": "✅ انجام شد", "callback_data": f"co:ok:{task_id}"},
                {"text": "⏭ وظیفهٔ بعدی", "callback_data": "co:next"},
            ],
            [
                {"text": "📘 راهنما", "callback_data": "co:guide"},
                {"text": "📋 وظایف من", "callback_data": "co:tasks"},
            ],
        ]
    }


def task_view(task: dict[str, Any], *, helper_label: str = "") -> tuple[str, dict[str, Any]]:
    """One group, the link, and the exact bots the volunteer must add."""
    bots = task.get("bots") or []
    lines = ["🤝 وظیفهٔ همکاری", ""]
    if helper_label:
        lines.append(f"همکار: {helper_label}")
    lines.append(f"📍 گروه: {_labelled(task)}")
    lines.append(group_link_line(task))
    lines.append("")
    if bots:
        lines.append(f"🤖 این {len(bots)} ربات را به گروه اضافه کن:")
        for bot in bots:
            username = str(bot.get("username") or "").strip()
            lines.append(f"   • @{username}" if username else f"   • ربات #{bot.get('id')}")
        lines.append("")
        lines.append(
            "بعد از اضافه‌کردن همهٔ ربات‌ها، «انجام شد» را بزن تا سیستم بررسی کند."
        )
    else:
        lines.append("ریباتی برای اضافه‌کردن در این گروه نمانده است.")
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
    return f"   ⚠️ {name} — {error or 'وضعیت نامشخص'}"


def result_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Answer to «انجام شد»: verified + next task, or what is still missing."""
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
            "بررسی خودکار الان ممکن نشد؛ وظیفه برای بررسی مدیر ثبت شد. "
            "می‌توانی دوباره «انجام شد» را بزنی."
        )
    else:
        lines.append("")
        lines.append("ربات‌های علامت‌خورده را اضافه/ادمین کن و دوباره «انجام شد» را بزن.")
    task_id = int(task.get("id") or 0)
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "🔎 بررسی دوباره", "callback_data": f"co:ok:{task_id}"},
                {"text": "⏭ وظیفهٔ بعدی", "callback_data": "co:next"},
            ],
            [{"text": "📘 راهنما", "callback_data": "co:guide"}],
        ]
    }
    return "\n".join(lines), keyboard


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
