"""Error classification for the membership engine (phase 2).

One place turns a Bot API answer into a decision: what a cell means, whether the
caller should wait, and what the owner must fix. Nothing here tries to get around
a Telegram limit: a group that refuses bots is reported, not forced; a rate limit
is respected, not circumvented.

Telegram policy is never bypassed:
* no automatic message to a group administrator,
* no second account created to add a bot,
* no retry before ``retry_after``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Reasons the owner sees in the Error Center.
REASON_LABELS_FA: dict[str, str] = {
    "verified": "عضو تأییدشده",
    "missing": "ربات در گروه نیست",
    "bot_removed": "ربات از گروه حذف شده",
    "group_gone": "گروه حذف یا غیرقابل‌دسترس شده",
    "broken_link": "لینک گروه نامعتبر است",
    "unaddable": "گروه قابل‌افزودن نیست (لینک ورود ندارد)",
    "no_rights": "دسترسی کافی نیست",
    "token_invalid": "توکن ربات نامعتبر است",
    "refuses_bots": "گروه ربات نمی‌پذیرد",
    "flood_wait": "محدودیت نرخ تلگرام (Flood Wait)",
    "api_unavailable": "API تلگرام در دسترس نیست",
    "unknown": "وضعیت نامشخص",
}

# Human action for each reason; the panel and the bot both show this text.
ACTION_LABELS_FA: dict[str, str] = {
    "verified": "هیچ کاری لازم نیست",
    "missing": "ربات را به گروه اضافه کن",
    "bot_removed": "ربات دوباره باید اضافه شود",
    "group_gone": "گروه را از فهرست بررسی کن یا حذف کن",
    "broken_link": "لینک تازهٔ گروه را در پنل ثبت کن",
    "unaddable": "لینک عمومی گروه را ثبت کن",
    "no_rights": "ربات را ادمین کن یا دسترسی بده",
    "token_invalid": "توکن ربات را در پنل ربات‌ها تازه کن",
    "refuses_bots": "گروه را غیرفعال کن (گزارش همکار تأیید شد)",
    "flood_wait": "چرخهٔ بعدی خودکار ادامه می‌دهد",
    "api_unavailable": "شبکه یا تونل را بررسی کن؛ چرخهٔ بعدی خودکار ادامه می‌دهد",
    "unknown": "بررسی دستی مدیر لازم است",
}


@dataclass(frozen=True)
class Recovery:
    """What to do with one answer."""

    reason: str
    cell_status: str
    retry_after: int | None = None
    stop_cycle: bool = False
    owner_action: bool = False
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def label_fa(self) -> str:
        return REASON_LABELS_FA.get(self.reason, self.reason)

    @property
    def action_fa(self) -> str:
        return ACTION_LABELS_FA.get(self.reason, "")


def classify(answer: dict[str, Any], *, was_verified: bool = False) -> Recovery:
    """Turn one ``verify_bot`` answer into a recovery decision.

    ``was_verified`` is the previous cell state: a bot that used to be inside and
    is not any more is "removed", not simply "not added yet".
    """
    status = str(answer.get("status") or "unknown")
    code = str(answer.get("error_code") or "")
    retry_after = answer.get("retry_after")
    text = str(answer.get("error") or "").lower()

    if status == "verified":
        return Recovery("verified", "verified", detail={"admin": bool(answer.get("admin"))})

    if retry_after:
        return Recovery(
            "flood_wait", "unknown", retry_after=int(retry_after), stop_cycle=True,
            detail={"code": code},
        )
    if code == "network":
        # No answer from Telegram: not a verdict, and hammering it wastes the
        # budget. The next tick tries again.
        return Recovery("api_unavailable", "unknown", retry_after=60,
                        stop_cycle=True, detail={"code": code})
    if code == "429" or "too many requests" in text or "flood" in text:
        # No retry_after given: still stop the cycle, the next tick continues.
        return Recovery("flood_wait", "unknown", retry_after=60, stop_cycle=True,
                        detail={"code": code})
    if answer.get("token_invalid") or code in {"401", "no_token"}:
        return Recovery("token_invalid", "unknown", owner_action=True,
                        detail={"code": code})
    if status == "needs_review":
        return Recovery("no_rights", "needs_review", owner_action=True,
                        detail={"code": code, "text": text[:180]})
    if status == "missing":
        if was_verified:
            return Recovery("bot_removed", "bot_removed",
                            detail={"code": code})
        return Recovery("missing", "missing", detail={"code": code})
    return Recovery("unknown", "unknown", owner_action=True,
                    detail={"code": code, "text": text[:180]})


def classify_chat(answer: dict[str, Any]) -> Recovery:
    """Turn one ``getChat`` answer into a reason before the cells are checked."""
    status = str(answer.get("status") or "unknown")
    code = str(answer.get("error_code") or "")
    if status == "gone":
        return Recovery("group_gone", "unknown", owner_action=True,
                        detail={"code": code})
    if status == "forbidden":
        return Recovery("no_rights", "needs_review", owner_action=True,
                        detail={"code": code})
    if code == "network":
        return Recovery("api_unavailable", "unknown", retry_after=60,
                        stop_cycle=True, detail={"code": code})
    if code == "no_token":
        return Recovery("token_invalid", "unknown", owner_action=True,
                        detail={"code": code})
    return Recovery("unknown", "unknown", detail={"code": code})


def classify_report(reason: str) -> Recovery:
    """A volunteer's report is a claim, never a verdict."""
    reason = (reason or "").strip()
    if reason == "refuses_bots":
        return Recovery("refuses_bots", "unaddable", owner_action=True)
    if reason == "bad_link":
        return Recovery("broken_link", "needs_review", owner_action=True)
    if reason == "admin_denied":
        return Recovery("no_rights", "needs_review", owner_action=True)
    return Recovery("unknown", "unknown", owner_action=True,
                    detail={"report": reason})
