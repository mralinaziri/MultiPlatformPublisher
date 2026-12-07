# TECHNICAL_DEBT — بدهی فنی و کیفیت کد

**سنجه‌های پایه:** ۵۳ فایل پایتون در `mpp/` · **۶۱٬۶۸۱ خط** · ۹۸ فایل تست ·
۸۶۸ تابع تست · ۶۶ جدول · اسکیمای v30.

---

## ۱. فایل‌های غول (God files)

| فایل | خط | مسئولیت‌های مخلوط |
|---|---|---|
| `mpp/admin/desktop.py` | ۶۵۵۲ | ۲۵ صفحه + ویجت + snapshot + ترجمهٔ وضعیت |
| `mpp/cli.py` | ۳۷۱۸ | ~۸۰ فرمان + چاپ + اعتبارسنجی + فرمت |
| `mpp/app.py` | ۳۳۴۱ | ساخت همهٔ سرویس‌ها + ~۹۰ متد دامنه + loopها |
| `mpp/admin/control_panel.py` | ۲۸۳۵ | پنل موازی Tk |
| `mpp/hub/ui.py` | ۲۷۲۸ | ربات/منو/ویو هاب |
| `mpp/dashboard_ui.py` | ۲۲۶۳ | HTML/CSS/JS اینلاین |
| `mpp/sub_bots.py` | ۱۹۰۱ | poller + منو + خرید + همکاری + AI |
| `mpp/dashboard.py` | ۱۸۰۷ | HTTP + API + auth |
| `mpp/admin/bot.py` | ۱۶۶۲ | ۳۶ فرمان + callback + ویو |

**اثر:** هر تغییر کوچک ریسک regression بالا دارد؛ مرور Diff سخت است (K-034).

## ۲. تکرار و دوگانگی

| مورد | جزئیات | اثر |
|---|---|---|
| چهار UI | Tk + Studio + Dashboard + CLI | هزینهٔ نگهداری ۴× برای یک دامنه |
| دو پنل Tk | `admin/desktop.py` و `admin/control_panel.py` | کدام مرجع است؟ |
| سه صفحهٔ همکاری | `HelpersPage`, `CooperationPage`, `CooperationCenterPage` | سردرگمی کاربر |
| دو سند معماری | `ARCHITECTURE.md` و `docs/ARCHITECTURE.md` | واگرایی (K-032) |
| آداپتورهای موازی | `platforms/base.py`, `base_adapter.py`, `contract.py`, `mock.py`, `mock_adapter.py`، `telegram_bot.py` و `telegram/bot_adapter.py` | سطح مبهم؛ کدام قرارداد رسمی است؟ |
| محاسبهٔ وضعیت مشتری | در `gate.py` (مرجع) + viewmodels + desktop + bot | ریسک واگرایی نمایش |

## ۳. کد مرده/مشکوک (نیازمند تأیید، حذف نشد)

| مورد | وضعیت |
|---|---|
| `mpp/platforms/telegram/telegram_user_adapter_alias.py` | نام «alias»؛ کاربرد واقعی نامشخص |
| `mpp/console.py`, `mpp/cli_console.py` | دو ماژول کنسول؛ استفاده محدود |
| `mpp/canary.py` | وجود دارد؛ در مسیر اجرای اصلی دیده نشد |
| `mpp/branding.py` | ممکن است با `hub/` و `ui_preferences` هم‌پوشانی داشته باشد |
| `scripts/groups_page.py`, `scripts/apply_subbot_profile.py` | اسکریپت یک‌بارمصرف |

**تأکید:** این‌ها «مرده» اعلام نمی‌شوند؛ فقط کاندید بازبینی‌اند.

## ۴. تست و کیفیت

| مورد | وضعیت | اثر |
|---|---|---|
| تعداد تست | ۸۶۸ تابع در ۹۸ فایل | خوب |
| نوع تست | همه با Bot API جعلی/DB موقت | پوشش رفتار شبکهٔ واقعی صفر (K-020) |
| Coverage gate | ندارد | افت پوشش بی‌صدا |
| Type checking | فقط `tsc` نیست؛ `mypy`/`pyright` ندارد | خطاهای نوعی دیر کشف می‌شوند |
| Lint | ruff با `E4,F` فقط | کیفیت سبک؛ کافی برای گیت، نه برای طراحی |
| TODO/FIXME | فقط **۲** مورد در `mpp/` | انضباط خوب |
| تست‌های وابسته به زمان | K-022 | ناپایداری گاه‌به‌گاه |
| CI | Windows-only، بدون ابری/JS test | لایهٔ ابر آزمون CI ندارد |

## ۵. وابستگی‌ها و بازتولیدپذیری

- `pyproject.toml` از `>=` استفاده می‌کند (بدون lock) → نصب‌های متفاوت.
- extras (`telethon`, `PySide6`, `Pillow`, `openpyxl`) اختیاری‌اند؛ نبود آن‌ها
  مسیرهای کد را در زمان اجرا fail می‌کند (مثلاً استوری).
- `cloud/package.json` + `package-lock.json` (دومی در `.gitignore` است!) →
  نصب Worker غیرقطعی.
- Python 3.12 در CI و `>=3.11` در پکیج؛ تست روی 3.11 اجرا نمی‌شود.

## ۵٫۱. شاهد اجرای واقعی در این ممیزی (2026-12-06)

| بررسی | فرمان | نتیجه |
|---|---|---|
| جمع‌آوری تست | `pytest --collect-only -q` | **915 تست** در 96 فایل |
| اجرای کامل | `pytest tests -q` | **3 شکست**، exit=1 |
| Lint | `ruff check .` | All checks passed |
| اسکن Secret | `scan_secrets.py --worktree` | clean (work tree) |

**علت هر سه شکست یکی است و از کار commit‌نشده می‌آید:** تغییر `mpp/config.py`
مقدار پروکسی SOCKS را از `socks5://` به `socks5h://` برده، ولی تست‌های
`tests/test_ai_proxy.py` و `tests/test_tunnel_proxy.py` هنوز رشتهٔ قدیمی را انتظار
دارند. این یک **ناسازگاری کار در جریان با تست** است، نه باگ موتور:

```
FAILED tests/test_ai_proxy.py::test_ai_settings_expose_the_tunnel_route_for_the_panel
FAILED tests/test_tunnel_proxy.py::test_config_loads_personal_account_and_proxy
FAILED tests/test_tunnel_proxy.py::test_set_proxy_and_proxy_commands_share_one_setting
AssertionError: assert 'socks5h://127.0.0.1:18080' == 'socks5://127.0.0.1:18080'
```

> **رفع شد (۲۰۲۶-۱۲-۰۶):** انتظار تست‌ها به `socks5h://` اصلاح شد (رفتار عمدی
> حفظ شد). هر سه تست سبزند، کل دو فایل `test_ai_proxy` + `test_tunnel_proxy`
> **۲۹ passed**، و `ruff check .` سبز است.
>
> همچنین حافظهٔ پروژه «847 تست» را ثبت کرده بود؛ عدد واقعی **915** است و سند
> `CURRENT_STATE.md` باید اصلاح شود (طبق AGENTS.md بند ۱ گام ۶، کد مرجع است).

## ۶. کار در جریان (uncommitted)

در پایان ممیزی، مجموعهٔ کار ابری در commit `a959036` ثبت شد (شامل `webhooks.js`).
تنها دو فایل تغییر commit­نشده ماند: `cloud/src/index.js` و `cloud/src/telegram.js`
(کار هم‌زمان یک نشست دیگر؛ دست‌نخورده ماند).

**درس:** قبلاً `cloud/src/index.js` به `webhooks.js`ی import می‌کرد که untracked بود؛
اگر همان مجموعه نصفه commit می‌شد، Worker منتشرنشده می‌شد. حالا هر دو در یک commit­اند
(ریسک رفع شد).

## ۷. مستندات

| مورد | وضعیت |
|---|---|
| حافظهٔ پروژه (`docs/project-memory/`) | ۶ سند + CHANGELOG؛ به‌روز |
| اسناد معماری | ۶ فایل در `docs/architecture/` + دو مرجع موازی |
| Docstring منسوخ | `plans.py` به `wallet.PLAN_PRICES_TOMAN` ارجاع می‌دهد که وجود ندارد |
| راهنمای فارسی | `RUNBOOK.md`, `USER_GUIDE_FA.md`, `ADVANCED_FA.md` |
| گزارش ممیزی قبلی | `PROJECT_AUDIT_REPORT/`, `docs/P0_REPORT.md` — خارج از این ممیزی |

## ۸. اولویت‌بندی بدهی (اثر × هزینه)

| اولویت | مورد | چرا |
|---|---|---|
| P0 | تقسیم `app.py` به سرویس‌های مستقل | پیش‌نیاز هر بازسازی |
| P0 | تعیین یک UI مرجع (Tk) و منجمد کردن بقیه | جلوگیری از کار موازی |
| P1 | ادغام سه صفحهٔ همکاری | سردرگمی عملیاتی |
| P1 | تست ابری در CI (`node --test` + wrangler dev) | استقرار ایمن |
| P1 | lockfile پایتون | بازتولیدپذیری |
| P2 | یکسان‌سازی قرارداد آداپتورها | کاهش کد مرده |
| P2 | پوشش mypy/pyright | کیفیت |
| P3 | ادغام Studio در رابط وب | هزینهٔ نگهداری |
