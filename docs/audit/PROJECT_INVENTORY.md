# PROJECT_INVENTORY — فهرست فنی پروژه

**تاریخ ممیزی:** ۲۰۲۶-۱۲-۰۶ · **Branch:** `main` · **آخرین commit بررسی‌شده:** `24471df`
**دامنه:** فقط بازرسی. هیچ فایل منبع، پیکربندی یا دیتابیسی در این میسیون تغییر نکرد.

> هر ادعای این سند به فایل واقعی ارجاع دارد. هر جا شاهد کافی نبود، صریحاً
> «تأییدنشده» علامت خورده است.

---

## ۱. زبان‌ها و زمان اجرا

| مورد | مقدار | شاهد |
|---|---|---|
| زبان اصلی | Python (`>=3.11`) | `pyproject.toml` → `requires-python` |
| نسخهٔ CI | Python 3.12 | `.github/workflows/ci.yml` |
| لایهٔ ابری | JavaScript (ESM، Cloudflare Workers) | `cloud/src/*.js`، `cloud/wrangler.jsonc` |
| لایهٔ دسکتاپ دوم | Python + PySide6 (اختیاری) | `mpp/studio/*`، `packaging/studio.spec` |
| تست ابری | Node test runner (`node --test`) | `cloud/test/worker.test.mjs` |
| مستندات/UI متنی | Persian (fa) | `docs/`، رشته‌های فارسی در کد |

## ۲. فریم‌ورک‌ها و کتابخانه‌های اصلی

| کتابخانه | نقش | مرجع |
|---|---|---|
| SQLAlchemy 2.x | ORM + Session | `mpp/database/` |
| cryptography (AES-256-GCM) | رمزنگاری اعتبارنامه‌ها و بکاپ | `mpp/security/crypto.py` |
| Telethon 1.36+ | اکانت شخصی MTProto (join/add/send) | `mpp/platforms/telegram/` |
| PySocks | پروکسی SOCKS برای Telethon | `pyproject.toml` |
| httpx | Bot API و AI (OpenAI-compatible) | `mpp/platforms/telegram_bot.py`, `mpp/ai/transport.py` |
| python-dotenv | بارگذاری `.env` | `mpp/config.py` |
| Tkinter (استاندارد پایتون) | پنل دسکتاپ اصلی | `mpp/admin/desktop.py` |
| PySide6 (extra) | MPP Studio | `mpp/studio/` |
| Pillow / openpyxl (extra) | تصویر / اکسل | `pyproject.toml` |

بدون فریم‌ورک وب سمت سرور: داشبورد وب با `ThreadingHTTPServer` استاندارد
(`mpp/dashboard.py`) و کنسول دوم (`mpp/dashboard_ui.py`).

## ۳. نقاط ورود (Entry points)

| نقطهٔ ورود | مسیر | توضیح |
|---|---|---|
| Console script | `mpp = mpp.cli:main` | `pyproject.toml [project.scripts]` |
| ماژول | `python -m mpp` | `mpp/__main__.py` → `cli.main` |
| اجرای سرویس | `mpp run [--confirm-live]` | `mpp/app.py::App.run_forever` |
| پنل Tk | `mpp gui` / launcher | `packaging/launcher_gui.py`, `mpp/admin/desktop.py` |
| Studio | `mpp studio` | `mpp/studio/app.py` |
| داشبورد وب | `mpp dashboard` | `mpp/dashboard.py` (127.0.0.1:8765) |
| لایهٔ ابری | `wrangler deploy` | `cloud/src/index.js` |
| نصب‌کننده‌ها | PyInstaller | `packaging/mpp.spec`, `packaging/studio.spec` |

## ۴. معماری کلی (خلاصه)

```
Telegram Sources ──(Bot API long-poll)──> BotUpdatePoller
        │                                     │
        │                          Collector / SourceCollector
        │                                     │
        │                          messages + media_assets (SQLite)
        │                                     │
        │                          PublishRouteService → routes
        │                                     │
        │                          QueueManager.enqueue (idempotent)
        │                                     │
        │                          Scheduler (serial, paced) → DeliveryManager
        │                                     │
        └────────────────── Adapters: telegram bot / user / bale / rubika / instagram
                                              │
                        deliveries + delivery_attempts + audit_logs

Interfaces: AdminBot (manager), SubBotService (per owner bot),
            DesktopApp (Tk), Dashboard (web), Studio (PySide6), CLI,
            Cloud Worker (webhook + D1 mirror + queue) ↔ HybridService
```

## ۵. ساختار پوشه‌ها

| مسیر | نقش | حجم (خط) |
|---|---|---|
| `mpp/core/` | صف، تحویل، زمان‌بند، نرخ، خطا، فرمت، متریک | ~۲٫۵k |
| `mpp/database/` | مدل‌ها (۶۵ کلاس/۶۶ جدول)، مهاجرت‌ها (v30)، اتصال WAL | models 1019 |
| `mpp/platforms/` | آداپتورها (Telegram Bot/User, Bale, Rubika, Instagram, Mock)، تونل، سشن | — |
| `mpp/customers/` | مشتری، پلن، اعتبار، دروازه، آنبوردینگ، پرداخت | service 1341 |
| `mpp/cooperation/` | ماژول «همکاری با ما» (گروه/همکار/ربات/وظیفه/رویداد) | ۵ فایل |
| `mpp/hybrid/` | همگام‌سازی با Worker ابری + اجرای job | ~۶ فایل |
| `mpp/hub/` | مرکز برند/محتوا/محصول/نمونه‌کار (ربات هاب) | service 1439, ui 2728 |
| `mpp/admin/` | ربات مدیر + پنل دسکتاپ Tk + viewmodels | desktop 6552, bot 1662 |
| `mpp/studio/` | اپ PySide6 (نسخهٔ دوم UI) | pages 1344 |
| `mpp/dashboard.py`, `dashboard_ui.py` | دو کنسول وب محلی | 1807 + 2263 |
| `mpp/ai/` | دستیار پشتیبانی، healer، سهمیه | — |
| `mpp/tunnel/` | مدیریت هستهٔ Xray/xhttp و probe | — |
| `mpp/security/` | AES-GCM، DPAPI، escrow، store، single-instance | — |
| `cloud/` | Worker + D1 + Queue + DO + cron | ۹ فایل JS |
| `tests/` | ۹۸ فایل، ۸۶۸ تابع تست · **۹۱۵ تست جمع‌آوری‌شده** (شاهد: `pytest --collect-only -q`) | — |
| `scripts/` | مهاجرت، اسکن Secret، ابزار ویندوز | — |
| `packaging/` | PyInstaller و نصب‌کننده‌ها | — |

## ۶. پایگاه داده

| مورد | مقدار |
|---|---|
| فناوری | SQLite (WAL) |
| فایل زنده | `data/mpp.db` (~۱٫۰MB در زمان ممیزی) |
| نسخهٔ اسکیما | ۳۰ (`mpp/database/migrations.py::SCHEMA_VERSION`) |
| جدول‌های زنده | ۶۶ |
| PRAGMAها | `journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`, `busy_timeout=10000` (`mpp/database/connection.py`) |
| جداول کلیدی | `sources`, `messages`, `media_assets`, `destinations`, `accounts`, `publication_jobs`, `deliveries`, `delivery_attempts`, `customers`, `credit_transactions`, `subscription_plans`, `payment_receipts`, `subscriber_onboarding`, `publish_routes`, `route_destinations`, `coop_*`, `telegram_updates`, `audit_logs`, `settings` |

آمار خوانده‌شده به‌صورت **read-only** (بدون هیچ نوشتن): ۴ اکانت، ۳ ربات، ۱ مشتری،
۱۵۷ مقصد، ۱۵۴ گروه همکاری، ۱۳۹ delivery، ۳ سورس، ۱۲ پلن، ۱۸۳ audit log.

## ۷. لایهٔ ابری

| سرویس | وضعیت در کد | استفادهٔ واقعی |
|---|---|---|
| Cloudflare Workers | پیاده‌شده (`cloud/src/index.js`) | `wrangler.jsonc` موجود؛ **استقرار تأییدنشده** |
| D1 | پیاده‌شده (`cloud/migrations/0001_init.sql`, `cloud/src/db.js`) | binding `MPP_DB` |
| Queues | پیاده‌شده (producer/consumer + DLQ) | صف `mpp-jobs` |
| Durable Object | `EnginePresence` (presence/routing) | binding `ENGINE_PRESENCE` |
| Cron | `*/5 * * * *` | watchdog/renew |
| Webhook | `POST /webhook/<secret-path>` | دریافت آپدیت در نبود PC |
| R2 | **استفاده نشده** | — |
| Docker | **وجود ندارد** | — |

جزئیات در `CLOUD_INFRASTRUCTURE_AUDIT.md`.

## ۸. پیکربندی و متغیرهای محیطی (فقط نام)

منبع: `.env.example` + `mpp/config.py` (خواندن `MPP_*`).

```
MPP_DB_URL، MPP_MASTER_KEY، MPP_ENGINE_SECRET، MPP_BOT_TOKEN، MPP_TELEGRAM_API_ID،
MPP_TELEGRAM_API_HASH، MPP_TELEGRAM_PROXY، MPP_PROXY_URL، MPP_BALE_TOKEN،
MPP_RUBIKA_TOKEN، MPP_INSTAGRAM_TOKEN، MPP_INSTAGRAM_USER_ID، MPP_CLOUD_URL،
MPP_CLOUD_ADMIN_TOKEN، MPP_GITHUB_TOKEN، MPP_TUNNEL_CORE_URL، MPP_AI_API_KEY،
MPP_AI_BASE_URL، MPP_AI_MODEL، OPENAI_API_KEY، OPENAI_BASE_URL،
MPP_DAILY_RESET_HOUR
```

مقادیر هرگز خوانده/چاپ نشدند. `.env` در `.gitignore` است.

## ۹. بیلد و استقرار

| مورد | جزئیات |
|---|---|
| بیلد پکیج | setuptools (`pyproject.toml`)، `pip install -e ".[dev]"` |
| بیلد ویندوز | PyInstaller: `packaging/mpp.spec`, `packaging/studio.spec` |
| CI | `.github/workflows/ci.yml` (Windows: compileall + ruff E4/F + pytest) |
| Secret scan | `.github/workflows/secret-scan.yml` + `scripts/security/scan_secrets.py` |
| استقرار ابر | `wrangler deploy` دستی (بدون CI) |
| استقرار دسکتاپ | نصب‌کنندهٔ سایلنت روی `%LOCALAPPDATA%\MultiPlatformPublisher` |

## ۱۰. وضعیت Git (در زمان ممیزی)

- Branch: `main`؛ HEAD هنگام شروع: `24471df`، و در جریان ممیزی commit تازهٔ
  `a959036` («Deploy the always-on Workers layer…») اضافه شد.
- کار ابری که ابتدا به‌صورت uncommitted بود، در `a959036` ثبت شد
  (`cloud/`, `mpp/hybrid/`, `mpp/cli.py`, `mpp/config.py`).
- در پایان ممیزی فقط دو فایل تغییر commit‌نشده باقی بود: `cloud/src/index.js`,
  `cloud/src/telegram.js` (کار در جریانِ یک نشست موازی). این‌ها **دست‌نخورده**
  ماندند.
- `git status` هیچ فایل حساس/دادهٔ واقعی نشان نمی‌دهد؛ `data/`, `logs/`, `.env`, `*.session`
  در `.gitignore` هستند.
- **ریسک تاریخچه:** کار هم‌زمان روی همین workspace باعث شد کار ابری وسط ممیزی
  commit شود؛ هر ارزیابی باید به commit مشخص (SHA) قید شود، نه به «وضعیت فعلی».

## ۱۱. آنچه در این میسیون انجام نشد

- هیچ ارسال واقعی به تلگرام، هیچ تماس با Bot API واقعی، هیچ استقرار ابری.
- هیچ مهاجرت/نوشتن روی `data/mpp.db` (فقط `mode=ro`).
- هیچ ارتقای وابستگی، هیچ تغییر کد، هیچ حذف فایل.
