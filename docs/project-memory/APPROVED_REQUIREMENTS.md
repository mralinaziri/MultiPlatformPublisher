# APPROVED_REQUIREMENTS — نیازمندی‌های تأییدشده

این سند فقط چیزهایی را ثبت می‌کند که مالک صریحاً تأیید کرده است. نیازمندی تازه بدون
تأیید مالک اینجا نوشته نمی‌شود؛ به `PENDING_TASKS.md` می‌رود تا تأیید شود.

ستون **وضعیت** یکی از `PLANNED | IN_PROGRESS | IMPLEMENTED | TESTED | VERIFIED | BLOCKED` است
و فقط با شاهد (کد/تست/اجرا) ارتقا می‌یابد.

## الف. هستهٔ فوروارد

| شناسه | نیازمندی | وضعیت | شاهد |
|---|---|---|---|
| R-001 | دریافت `channel_post` از کانال مبدأ با ربات ادمین | `TESTED` | `mpp/collectors/`, `tests/` |
| R-002 | فوروارد فقط پیام‌های دارای 📞 در متن یا کپشن | `TESTED` | فیلتر collector |
| R-003 | فوروارد **اصل** بدون بازنویسی متن/کپشن/فرمت/آلبوم | `TESTED` | `forwardMessage`/`forwardMessages` |
| R-004 | یکتایی پیام مبدأ و عدم پردازش دوباره | `TESTED` | یکتایی `(source_id, source_message_id)` |
| R-005 | dedupe رسانه با SHA-256 روی همان ماشین | `TESTED` | `mpp/media/` |
| R-006 | نگاشت ثابت مقصد↔حساب ارسال | `TESTED` | `routes`, `mpp/core/routing_engine.py` |
| R-007 | خطای `FloodWait` فقط همان حساب را متوقف کند | `IMPLEMENTED` | `mpp/core/rate_limiter.py` |
| R-008 | هیچ ارسال تکراری خودکار در نتیجهٔ نامشخص (ADR-007) | `TESTED` | ماشین وضعیت `unknown_result` |
| R-009 | پنجرهٔ ارسال و Kill Switch قابل تنظیم | `IMPLEMENTED` | `mpp/core/scheduler.py` |
| R-010 | پیش‌نمایش بدون ارسال (`dry-run` / `demo`) | `TESTED` | `python -m mpp demo` |

## ب. پلتفرم‌ها و حساب‌ها

| شناسه | نیازمندی | وضعیت | شاهد |
|---|---|---|---|
| R-020 | آداپتور Telegram Bot با `getChatMember`/`getChat` | `TESTED` | `mpp/platforms/` |
| R-021 | اکانت شخصی MTProto (Telethon) با Session رمزنگاری‌شده | `IMPLEMENTED` | `mpp/platforms/telegram_session.py` |
| R-022 | تونل محلی برای Bot API (پورت محلی) | `IMPLEMENTED` | `mpp/tunnel/` |
| R-023 | آداپتور Mock برای تست بدون شبکه | `TESTED` | `mpp/platforms/` |
| R-024 | Instagram: مسدود با `BLOCKED_BY_STORAGE_POLICY` (نه ارسال ناقص) | `IMPLEMENTED` | ماتریس آداپتورها |
| R-025 | Bale و Rubika پشت Feature Toggle (فقط متن) | `IMPLEMENTED` | ماتریس آداپتورها |

## ج. مشتری، اشتراک و پرداخت

| شناسه | نیازمندی | وضعیت | شاهد |
|---|---|---|---|
| R-030 | پنل اشتراک مشتری با تعرفه و سهمیه | `TESTED` | `mpp/customers/`, `tests/test_payment_flow.py` |
| R-031 | دفتر اعتبار (`credit_transactions`) و کسر به‌ازای تحویل | `TESTED` | `mpp/customers/` |
| R-032 | گیت مشتری پیش از ارسال (اشتراک منقضی = ارسال نشود) | `TESTED` | `mpp/customers/gate.py` |
| R-033 | پرداخت دستی/تأیید مدیر؛ بدون درگاه آنلاین | `TESTED` | `tests/test_payment_flow.py` |

## د. مرکز برند (Hub)

| شناسه | نیازمندی | وضعیت | شاهد |
|---|---|---|---|
| R-040 | `/start` فقط پیام خوشامد + منوی برند؛ بدون قیف انبوردینگ اجباری | `IN_PROGRESS` | `mpp/hub/ui.py` (commit‌نشده) |
| R-041 | ورود به پنل فوروارد فقط با انتخاب صریح کاربر | `IN_PROGRESS` | `mpp/hub/ui.py` |
| R-042 | ثبت سفارش/پیام در `hub_messages` حتی بدون اعلان تلگرامی | `IN_PROGRESS` | `mpp/hub/service.py` |
| R-043 | آمار بازدید هر بخش بدون تاریخچهٔ شخصی | `IN_PROGRESS` | `hub_usage` |
| R-044 | محتوا در دیتابیس، نه در سورس | `IN_PROGRESS` | `hub_content` |

> وضعیت `IN_PROGRESS` برای هاب به این دلیل است که کد آن در درخت کاری هست ولی
> **commit نشده**؛ مرجع وضعیت، کد واقعی است (AGENTS.md بند ۴).

## ه. امنیت و عملیات

| شناسه | نیازمندی | وضعیت | شاهد |
|---|---|---|---|
| R-050 | توکن/`api_hash`/Session فقط رمزنگاری‌شده | `IMPLEMENTED` | `mpp/security/` |
| R-051 | هیچ Secret در صفحه، لاگ و خروجی CLI | `TESTED` | `tests/test_redaction.py` |
| R-052 | `/api/*` بدون کوکی/هدر توکن → `403`؛ نوشتن‌ها Origin هم‌مبدأ | `TESTED` | `mpp/dashboard.py` |
| R-053 | کال‌بک‌های `adm:` با `admin_ids` بررسی شوند | `TESTED` | `mpp/admin/` |
| R-054 | کانال اجباری fail-closed | `IMPLEMENTED` | `mpp/membership.py` |
| R-055 | بکاپ رمزنگاری‌شده + `integrity_check` + بازگردانی | `IMPLEMENTED` | `mpp/backup/` |
| R-056 | مخزن GitHub فقط کد و مستندات امن؛ هیچ Secret | `IMPLEMENTED` | `.gitignore`, `scripts/security/scan_secrets.py`, CI |

## ز. همکاری با ما (Cooperation)

| شناسه | نیازمندی | وضعیت | شاهد |
|---|---|---|---|
| R-070 | دکمهٔ همکاری در همهٔ ربات‌ها برای هر کاربر، حتی بدون اشتراک | `TESTED` | `mpp/admin/bot.py` (`h:help` → `co:*`)، `mpp/sub_bots.py`، `tests/test_cooperation_module.py` |
| R-071 | هر درخواست یک لینک گروه + فهرست ربات‌های غایب آن گروه | `TESTED` | `CooperationService.request_task` |
| R-072 | توزیع تصادفی، بدون تخصیص هم‌زمان یک گروه به دو نفر | `TESTED` | ایندکس `uq_coop_open_task_group`، تست هم‌زمانی ۶ رشته |
| R-073 | «وظیفهٔ بعدی» برای آزادسازی گروه و مهلت/آزادسازی خودکار | `TESTED` | `request_task(next_task=True)`، `release_expired()` |
| R-074 | تأیید واقعی حضور هر ربات؛ در نبود پاسخ، تأیید دستی مدیر | `TESTED` | `BotMembershipVerifier`، `owner_approve/owner_reject` |
| R-075 | ربات‌های پویا؛ ربات تازه، گروه‌های تکمیل‌شده را دوباره باز می‌کند | `TESTED` | `sync_bots()` + `_reopen`، تست dynamic |
| R-076 | آمار، تاریخچهٔ فعالیت و عدم نمایش لینک/دادهٔ سایر همکاران | `TESTED` | `stats()`، `events()`، `helper_history()` |
| R-077 | پنل مدیریت فارسی: آمار، فیلتر/جست‌وجو، ویرایش، بازگرداندن، ربات‌ها | `IMPLEMENTED` | `CooperationCenterPage` (باز‌کردن پنل در این محیط تست نشده) |

## و. معماری Always-On (پیاده‌شده و مستقر روی Cloudflare — ۲۰۲۶-۱۲-۱۷)

| شناسه | نیازمندی | وضعیت | یادداشت |
|---|---|---|---|
| R-060 | Cloud با خاموش بودن کامپیوتر فعال بماند (وب‌هوک/API/صف) | `VERIFIED` | `cloud/` روی Cloudflare مستقر است (`Worker 138cd1e9…`)؛ وب‌هوک واقعی تلگرام در حالت موتور خواب/stale پاسخ ۲۰۰ گرفت (CURRENT_STATE بخش ۱۳) |
| R-061 | عملیات وابسته به Windows در صف ذخیره شود و پس از روشن شدن اجرا شود | `VERIFIED` | صف D1 + `claim` موتور؛ جاب `admin_command` در حالت خواب صف شد و پس از روشن شدن موتور `done` شد (CURRENT_STATE بخش ۱۳) |
| R-062 | عملیات تکراری اجرا نشود (idempotency + lease) | `TESTED` | `processed_cloud_jobs` + `lease_until`؛ تست‌های `tests/test_hybrid*.py` و `cloud/test/*.test.mjs` (۴۵ تست Node) |
| R-063 | سلامت موتور با Heartbeat کنترل شود | `TESTED` | thread مستقل `hybrid-heartbeat` + `engineState` + `data/engine-alive.json`؛ لاگ موتور و `/health` ابر |
| R-064 | Session و `api_hash` هرگز به Cloud نرود | ✅ قاعدهٔ ثابت | در ADR-004 قفل شده است |

> **هشدار برای Agentها:** ادعای وضعیت R-060 تا R-063 فقط با شاهد اجرایی یا تست در
> `CURRENT_STATE.md` مجاز است؛ تنها سند معتبر برای وضعیت، همین جدول و `CURRENT_STATE.md` است.
