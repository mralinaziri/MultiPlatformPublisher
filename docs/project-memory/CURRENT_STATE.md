# CURRENT_STATE — وضعیت فعلی توسعه

**تاریخ ثبت:** ۲۰۲۶-۱۲-۱۷ · **Branch:** `main` · **نسخهٔ پروژه:** `3.0.0`
**Repository:** `alinaziri1381/MultiPlatformPublisher`

> **۲۰۲۶-۱۲-۲۰ (حالت امن سرور + help کامپیوتر):** پیش‌فرض `start-panel.sh` حالا `MPP_HEAVY_WORK=safe` است: سرور ۵۱۲MB خودش دانلود/استوری/tickهای گروه/همگام‌سازی ابر/بکاپ خودکار را انجام می‌دهد ولی با یک `HeavyWorkGate` مشترک (پیش‌فرض ۱ کار سنگین هم‌زمان) و سقف‌های قابل تنظیم: دانلود حداکثر ۱۰MB/۴۵ ثانیه، استوری حداکثر ۸MB/۱۶M پیکسل/۳۰ ثانیه (`MPP_HEAVY_MAX_DOWNLOAD_MB`, `MPP_HEAVY_MAX_CONCURRENT`, `MPP_HEAVY_MAX_STORY_MB`, `MPP_HEAVY_MAX_STORY_PIXELS`, `MPP_HEAVY_DOWNLOAD_TIMEOUT_SECONDS`, `MPP_HEAVY_STORY_TIMEOUT_SECONDS`). دانلود بزرگ‌تر/وقتی اسلات پر است → `HeavyWorkDeferred`، پیام فارسی به مالک و ثبت در جدول `heavy_download_tasks`؛ استوری بزرگ‌تر → `needs_manager_review` با کد `HEAVY_WORK_LIMIT`؛ اسلات پر → برگشت به صف با ۳۰ ثانیه تأخیر. `MPP_HEAVY_WORK=0` همان حالت خاموش قبلی و `=1` سقف‌ها را برمی‌دارد (پیش‌فرض ویندوز/تست `full`). هماهنگی: سرور صاحب صف است و `/api/helper/claim` (claim اتمی با lease ۱۸۰ ثانیه) و `/api/helper/result` پشت `X-MPP-Token` دارد؛ `/health` نقش (`primary`/`helper`)، `heavy_mode` و شمارش `helper_tasks` را بدون راز نشان می‌دهد. کامپیوتر با `MPP_PRIMARY_URL` و `MPP_HELPER_TOKEN` در `.env` وارد حالت helper می‌شود: فوروارد محلی (`_publish_allowed=False`)، bot polling/پنل‌ها/زیرربات‌ها، حلقهٔ نگهداری و `HybridEngine` را شروع نمی‌کند و فقط `Coordinator` را اجرا می‌کند که کارهای دانلود را با سقف کامل ویندوز انجام داده، فایل را با ربات مدیر به چت می‌فرستد و نتیجه را گزارش می‌کند. استوری بزرگ‌تر از سقف خودکار به کامپیوتر منتقل نمی‌شود و در review می‌ماند (K-122). تست‌های تازه در `tests/test_heavy_work_and_helper.py` (۱۶ تست) + `test_hosted_optimizations.py` پاس شد؛ ADR-015، K-121/K-122 و T-130/T-131 ثبت شد. اجرای واقعی روی Wispbyte و helper ویندوز هنوز انجام نشده.

> **۲۰۲۶-۱۲-۱۹ (حالت سبک سرور — `MPP_HEAVY_WORK`):** حالت `HeavyWorkConfig` با `MPP_HEAVY_WORK` اضافه شد؛ `start-panel.sh` پیش‌فرض `0` می‌گذارد و ویندوز/تست‌ها پیش‌فرض `True` دارند. در حالت خاموش این کارهای سنگین کنترل می‌شوند: ۱) دانلود مدیا و آپلود فایل دانلودشده (`/dl`, `/mp3`, yt-dlp/ffmpeg) — رد با پیام روشن؛ ۲) پردازش تصویر/استوری ۹:۱۶ (Pillow/ffmpeg) — `HEAVY_WORK_DISABLED`/review و `heavy-work-disabled`؛ ۳) همگام‌سازی خودکار گروه/عضویت (`onboarding.verify_due`, `cooperation_health.tick`, `_cooperation_phase5_tick`, `run_auto_recheck`) — رد؛ ۴) همگام‌سازی خودکار ابر (`HybridEngine._schedule_sync`) — رد، heartbeat/صف روشن؛ ۵) بکاپ خودکار (`maybe_auto_backup`) — رد، بکاپ دستی روشن. فوروارد هسته/رسانه، پنل، `/health`، prune و پاک‌سازی موقت روشن می‌مانند. `mpp doctor` فیلد `heavy_work` و لاگ شروع پیام حالت روشن/سبک را دارد. تست‌های تازه در `tests/test_hosted_optimizations.py` (config، Downloader، TelegramPlatformAdapter story، HybridEngine، maybe_auto_backup، start-panel.sh) پاس شدند؛ ADR-014 و K-121 ثبت شد. تست کامل `pytest`/`ruff` و بستهٔ نهایی در انتهای همین ورودی ثبت می‌شوند. اجرای واقعی روی Wispbyte هنوز انجام نشده.

> **۲۰۲۶-۱۲-۱۹ (بهینه‌سازی Wispbyte — ۵۱۲MB رم / ۱GB دیسک / ۳۵٪ CPU):** پنل وب با `BoundedThreadingHTTPServer` حداکثر ۶–۸ worker و timeout ۱۵ ثانیه دارد؛ SQLite فقط برای فایل `pool_size=4, max_overflow=6` (حداکثر ۱۰ اتصال)، `cache_size=-2048` (۲MiB برای هر اتصال) و `temp_store=FILE` دارد. متغیرهای `MPP_LOG_MAX_BYTES`، `MPP_LOG_BACKUP_COUNT`، `MPP_BACKUP_KEEP_DAILY`، `MPP_BACKUP_KEEP_WEEKLY` و `MPP_WEB_MAX_WORKERS` با clamp اضافه شدند. `start-panel.sh` سقف‌ها را روی ۶ worker، لاگ ۲MB×۲، بکاپ ۲ روزانه+۱ هفتگی می‌گذارد و `MALLOC_ARENA_MAX=2`، `PYTHONDONTWRITEBYTECODE=1`، `ulimit -c 0` و محدودکردن threadهای BLAS را اعمال می‌کند؛ پورت را از `MPP_WEB_PORT`/`PORT`/`SERVER_PORT` می‌خواند. `serve` هنگام شروع فایل‌های موقت/دانلود قدیمی، بکاپ‌های اضافی و `mpp.log.N` اضافه را پاک می‌کند و کد خروج ۱۳۷ (OOM/SIGKILL) را در supervisor با پیام مشخص و backoff ۵..۶۰ ثانیه ری‌استارت می‌کند. `MPP_DATA_DIR` حالا دیتابیس SQLite را هم جابه‌جا می‌کند مگر `MPP_DB_URL` صریح باشد. **اندازه‌گیری واقعی:** ویندوز `serve` روی DB خالی ۹۱٫۹MB RSS / ۷۳٫۶MB private (۱۴ thread)، روی کپی DB زنده ۸۸MB RSS (۱۴ thread) و چرخهٔ mock ۸۲٫۷→۸۴٫۳MB. کانتینر لینوکسی واقعی با `--memory=512m --memory-swap=512m --cpus=0.35`: کل کانتینر بی‌کار ۱۰۰–۱۰۸MiB/۵۱۲MiB، Python ۸۴MiB RSS (۷ thread)، CPU بی‌کار ۰٫۱۶–۰٫۲۳٪، `/app` ۹۵MB (شامل venv)، `/health` 200، `/` بدون کوکی 401، ورود 303، پنل و API 200؛ `kill -9` فرزند → لاگ «killed (code 137, likely the memory limit)» + ری‌استارت در ۵ ثانیه → `/health` دوباره 200؛ `docker stop` خروج تمیز (کد ۰، OOM=false). چرخهٔ mock در همان پروسه: تحویل `published` با `remote_id`. بستهٔ Desktop از نو ساخته شد: **۴٬۱۶۸٬۹۰۷ بایت (۴٫۰MB)، ۲۳۵ فایل، استخراج ۱۴MB، SHA-256 `a7e15a99…c595c9c`** و روی DB خالی از داخل خود بسته بوت و `/health` 200 شد. **تست‌نشده:** اجرای واقعی روی Wispbyte، DB زنده/تلگرام واقعی در کانتینر، و تست فوروارد از صف (T-115/T-117). خطر ارسال دوباره با موتور ویندوزی روشن در K-118 ثبت شد؛ موتور محلی و Task Scheduler دست‌نخورده ماندند. نتیجهٔ تست نهایی: `pytest tests -q` کامل → ۱٬۱۶۹ تست، exit 0؛ `ruff check .` → exit 0؛ `bash -n deploy/panel/start-panel.sh` → exit 0.

> **۲۰۲۶-۱۲-۱۹ (هاست پایتونی لینوکس — `mpp serve`):** نقطهٔ ورود واحد `python -m mpp serve --confirm-live` اضافه شد که موتور/worker، پنل وب/API و `/health` را در یک پروسه اجرا می‌کند. `MPP_DATA_DIR` (مسیر پایدار داده)، SQLite ثابت در `start-panel.sh` (انتخاب PostgreSQL در پنل فقط برچسب است و استفاده نمی‌شود)، الزام `MPP_WEB_TOKEN` برای bind غیرلوکال با صفحهٔ ورود و محدودیت تلاش، `/health` عمومی بدون راز (DB + heartbeat)، supervisor با backoff و هندل SIGTERM، `requirements.txt` پین‌شده (۱۸ بستهٔ runtime) در ریشه و `deploy/panel/`، و به‌روزرسانی `mpp.service`/`install.sh`/`.env.example`/`docs/DEPLOY_LINUX_FA.md` بخش ۰. تست واقعی: Docker لینوکسی (Debian/glibc + Python 3.12.16) build و run شد؛ `/health` → 200، ورود/پنل/API → 200، کشتن پروسهٔ فرزند → ری‌استارت خودکار و `/health` دوباره 200، `docker stop` → خروج تمیز. ارسال واقعی به کانال «اتـو آریـا» (`-1002201010057`) با `@alinaziribot`: `getChat`/`sendMessage`/`deleteMessage` سبز (پیام ۱۱۲۹ ارسال و حذف شد). مرورگر واقعی (Chrome headless/CDP): ورود، ۱۴ گروه منو، ۳۰ پنل، ۹ API خواندنی بدون خطا. کپی دیتابیس زنده: مهاجرت pending صفر، ۴۰٬۵۷۷ ردیف بدون تغییر. بستهٔ نهایی Desktop (`mpp-panel-bundle.tar.gz`، SHA-256 `865eb1a7…`، ۲۴۶ فایل، ۵٫۲MB) شامل DB زنده، `.env` ابر و `start-panel.sh` تازه است؛ کلید اصلی در `mpp-key-escrow.json` + گذرواژهٔ Desktop ذخیره شد و با رمزگشایی هر ۷ توکن ربات تأیید شد. کل مجموعهٔ تست پس از تغییرات: `pytest tests -q` → exit 0 (۱۱۵۵ تست جمع‌آوری‌شده، صفر خطا)؛ `ruff check .` و `git diff --check` پاس. هنوز روی هاست واقعی علی اجرا نشده و یک فوروارد کامل از صف روی لینوکس دیده نشده است.

> **۲۰۲۶-۱۲-۱۷ (بستهٔ پنل هاست):** سرور مالک پنل Pterodactyl با ۵۱۲MB رم/۱GB دیسک و بدون SSH/systemd است؛ `deploy/panel/start-panel.sh` + `requirements.txt` اضافه شد و `make_server_bundle.py --profile panel` بستهٔ سبک ۵٫۱MB (۱۹۳ فایل، بدون تست/مستندات/assets/scripts/tools) می‌سازد و settings را direct می‌کند. تست: `pytest tests/test_linux_deploy.py -q` → ۷ passed؛ `ruff check .` پاس؛ `bash -n start-panel.sh` پاس؛ ساخت واقعی بستهٔ پنل موفق؛ اجرای روی پنل انجام نشده. جزئیات در `docs/DEPLOY_LINUX_FA.md` بخش ۸.

> **۲۰۲۶-۱۲-۱۷ (بستهٔ استقرار لینوکس):** `deploy/linux/` (نصب‌کنندهٔ Debian/Ubuntu، `mpp.service` با ری‌استارت خودکار، تایمر بکاپ روزانهٔ `/var/backups/mpp`، `import-key.py` برای انتقال کلید escrow ویندوز به `MPP_MASTER_KEY` در `.env`، `prepare_settings.py` برای حالت direct/proxy، `check-network.sh`)، `scripts/linux/make_server_bundle.py` برای ساخت بستهٔ انتقال از نصب زنده، و راهنمای `docs/DEPLOY_LINUX_FA.md`. کلید DPAPI ویندوزی روی لینوکس باز نمی‌شود و مسیر رسمی، فایل escrow است. حالت پیش‌فرض سرور direct است (بدون پروکسی 10808) چون سرور خارج از ایران مستقیم به تلگرام و Worker وصل می‌شود؛ حالت proxy فقط برای سرور فیلترشده است. تست: `pytest tests/test_linux_deploy.py -q` → ۶ passed؛ `ruff check .` پاس؛ `bash -n` سه اسکریپت پاس؛ ساخت بستهٔ واقعی از نصب زنده → ۸٫۹MB و بدون `master.key`/`backups`/`logs`/`tests`/`cloud`. **روی سرور واقعی اجرا نشده** چون سرور هنوز در دسترس نیست.

> توجه: GitHub هنگام Push اعلام می‌کند مخزن به
> `mralinaziri/MultiPlatformPublisher` منتقل شده است. URL فعلی `origin` با
> redirect کار می‌کند؛ تغییر آن به تصمیم مالک است.

> این سند **حافظهٔ اصلی ایجنت** است. اگر با کد ناسازگار بود، کد مرجع است و این سند
> باید اصلاح شود (AGENTS.md بند ۱ گام ۶).


> **۲۰۲۶-۱۲-۱۳ (فاز ۳، برنچ `feat/mpp-phase3-bot-ux`):** منوی «همکاری با ما» با هر شش گزینه، پیشرفت «X از Y ربات»، پنج دکمهٔ مأموریت، سه گزارش همکار، صف بررسی مدیر و اعلان‌های صف‌شده کار می‌کنند؛ همه با API شبیه‌سازی‌شده تست شده‌اند. `my_chat_member` الان از `getUpdates` به ماتریس می‌رسد و صف «نیازمند اصلاح» مسیر اصلاح شناسه دارد. K-093 بسته شد: `pytest tests` بدون `--deselect` → **۱۰۰۷ passed، ۱ skipped، ۷۲۳.۶s، exit 0**؛ `ruff check .` → exit 0. هیچ‌کدام از این مسیرها روی تلگرام واقعی و دیتابیس واقعی مالک آزموده نشده است.

> **۲۰۲۶-۱۲-۱۰ (فاز ۲، برنچ `feat/mpp-phase2-core`):** ماتریس عضویت گروه × ربات پیاده شد؛ مهاجرت v32 فقط افزودنی است (سه جدول تازه + ۱۲ ستون + دو ایندکس) و روی کپی دیتابیس واقعی `31 -> 32` بدون تغییر هیچ شمارشی اجرا شد. اسکن هر خانه با Bot API، توزیع با امتیاز، سقف همکار و آزادسازی خودکار در `_maintenance_loop` هست. تست: ۹۷۹ passed، ۱ skipped، ۶۹۰s، exit 0 (یک تست قدیمی `test_admin_bot` که پیش از این هم بدون شبکه هنگ می‌کند استثنا شد — K-093). UI تازه‌ای ساخته نشد و هیچ‌کدام از این مسیرها روی تلگرام واقعی آزموده نشده است.

> **۲۰۲۶-۱۲-۰۹:** صف کهنه با TTL ۴۸h (`[scheduler] delivery_ttl_hours`) تمیز شد (۱۸۲۳ تحویل `expired`، صفر `pending` بالای ۴۸h) و محافظ مقصد (`[maintenance] destination_fail_limit = 5`) اضافه شد: گروهی که پشت سر هم `PERMISSION_DENIED` بگیرد از چرخهٔ ارسال کنار می‌رود و با `mpp unblock-destinations --apply` برمی‌گردد. تست: ۹۸۶ passed.

---

## ۱. تصویر کلی مخزن

| سنجه | مقدار |
|---|---|
| فایل‌های tracked | ۳۴۷ |
| Commitهای تاریخچه | ۳۴ |
| تست‌های collect‌شده | ۸۴۷ |
| زبان اصلی | Python (پروژه: `mpp/`, تست: `tests/`) |
| CI | `.github/workflows/ci.yml` (Windows: compileall + ruff + pytest) |
| اسکن Secret در CI | `.github/workflows/secret-scan.yml` (درخت کاری + کل تاریخچه) |
| مستندات ریشه | `README.md`, `ARCHITECTURE.md`, `AGENTS.md`, `SECURITY.md` |

## ۲. وضعیت قابلیت‌ها (بر اساس کد واقعی)

| قابلیت | وضعیت | شاهد |
|---|---|---|
| جمع‌آوری `channel_post` با ربات ادمین | `TESTED` | `mpp/collectors/`, `tests/` |
| فیلتر 📞 و فوروارد اصل | `TESTED` | آداپتور تلگرام |
| صف SQLite WAL + TTL + claim | `TESTED` | `mpp/core/queue_manager.py` |
| زمان‌بند هر-حساب-سریالی + pacing | `TESTED` | `mpp/core/scheduler.py` |
| ماشین وضعیت تحویل و `unknown_result` | `TESTED` | `mpp/core/delivery_manager.py` |
| مشتریان، اشتراک، اعتبار، پرداخت دستی | `TESTED` | `mpp/customers/` |
| آداپتور Telegram Bot / Mock | `TESTED` | `mpp/platforms/` |
| Instagram (مسدود عمدی) / Bale / Rubika | `IMPLEMENTED` | ماتریس آداپتورها |
| اکانت شخصی MTProto (Telethon) | `IMPLEMENTED` | `mpp/platforms/telegram_session.py` |
| تونل محلی Bot API (شامل xhttp) | `TESTED` | `mpp/tunnel/`, `tests/test_tunnel_stream_settings.py`, `tests/test_tunnel_xhttp.py` |
| رمزنگاری AES-GCM + DPAPI + Redaction | `IMPLEMENTED` | `mpp/security/`, `tests/test_redaction.py` |
| بکاپ رمزنگاری‌شده + بازگردانی | `IMPLEMENTED` | `mpp/backup/` |
| رابط‌ها: ربات مدیر، کنسول وب، دسکتاپ، CLI | `IMPLEMENTED` | `mpp/admin/`, `mpp/dashboard.py`, `mpp/cli.py` |
| **مرکز برند (هاب)** | `TESTED` | `mpp/hub/`, `tests/test_hub.py`, `tests/test_hub_brand.py` — commit `ac525ee` |
| ردیف چهارم منو + امتحان یار | `IMPLEMENTED` (تست خودکار سبز، در چت واقعی دیده نشده) | `MAIN_WIDE`/`hub:exam` با خرید اشتراک ریالی (۲٬۵۰۰٬۰۰۰ / ۵٬۰۰۰٬۰۰۰ / ۷٬۵۰۰٬۰۰۰ / ۱۰٬۰۰۰٬۰۰۰ ریال؛ کارت داخل `<code>` + دکمهٔ `copy_text`) و دانلود APK (نام → نام خانوادگی → مقطع → صندوق `exam_apk`)؛ لینک `exam_url` هنوز ثبت نشده |
| سرعت تحویل آپدیت هاب | `TESTED` | claim نگه‌داشته‌شده در لبه (`wait_seconds=۸`، ~۱۴ کوئری D1 در هر claim، idle ≈ ۹٬۶۰۰ درخواست/روز به‌جای ۸۶٬۴۰۰)، claim پشت‌سرهم تا خالی شدن صف، `sync` در نخ پس‌زمینه و بازگشت خودکار به فاصلهٔ ۱ ثانیه اگر Worker hold نکند — `tests/test_hybrid_engine.py`، `cloud/test/worker.test.mjs` |
| **خرید درون هر ربات + رسید به مالک** | `TESTED` | `plans_view`/`handle_receipt_photo` در `mpp/sub_bots.py`، `AdminBot.send_receipt_card`، تحویل تصمیم با `SubBotService.send_to`، `tests/test_subbot_purchase.py` — commit `6f5b9f0`؛ در تلگرام واقعی دیده نشده (K-045) |
| **لایهٔ Cloud / Always-On** | `DEPLOYED` (۲۰۲۶-۱۲-۰۶) | `cloud/` روی Cloudflare: `https://mpp-hybrid.alinaziri1381.workers.dev` (D1 `mpp-hybrid`، صف `mpp-jobs`/`mpp-jobs-dlq`، Cron `*/5`)؛ `cloud/test/worker.test.mjs` ۱۱ passed؛ وب‌هوک ۶ ربات ثبت و آپدیت واقعی دریافت شد |
| **Heartbeat و Engine Supervisor** | `TESTED` (محلی) | `mpp/hybrid/engine.py`، `mpp/hybrid/service.py`، `tests/test_hybrid_engine.py` |
| **ماژول همکاری با ما** | `TESTED` | `mpp/cooperation/` (service/verifier/texts/models/matrix/health/distribution/recovery) + فاز ۳ (`router.py`, `notify.py`)؛ مهاجرت‌های ۲۹/۳۲/۳۳؛ پنل `CooperationCenterPage`؛ `tests/test_cooperation_module.py` + `tests/test_coop_bot_flow.py` ۱۸ تست تازه؛ در تلگرام واقعی اجرا نشده (K-051) |
| **ربات همکاری (فاز ۳) و اعلان صف‌شده (فاز ۲.۵)** | `TESTED` | منوی شش‌گزینه‌ای، پیشرفت مأموریت، پنج دکمهٔ واقعی، سه گزارش با صف بررسی، صفحهٔ گزارش مدیر، اعلان از `_maintenance_loop`؛ `pytest` ۱۰۲۱ passed exit 0؛ ماتریس روی دیتابیس واقعی هنوز صفر سطر است و اسکن واقعی اجرا نشده |
| **پنل زیرساخت و سلامت ۲۴/۷** | `IMPLEMENTED` | `InfrastructurePage` در `mpp/admin/desktop.py` (بازکردن پنل در این محیط تست نشده) |

جزئیات نیازمندی‌ها: [`APPROVED_REQUIREMENTS.md`](APPROVED_REQUIREMENTS.md)

## ۳. وضعیت درخت کاری در لحظهٔ ثبت

```text
Branch: main
Working tree: clean (هیچ فایل modified یا untracked ندارد)
HEAD = origin/main = b7a60a0  (پیش از commit این به‌روزرسانی حافظه)
```

**تفسیر:** دو کار commit‌نشده در دو Commit جدا منتشر شد (به تصمیم مالک):
`5568e24` ماژول همکاری/HELP + تست‌هایش، و `b7a60a0` لایهٔ Hybrid (Worker + D1 + صف +
موتور ویندوز + پنل زیرساخت + حافظهٔ پروژه). برخی هانک‌های سیم‌کشی همکاری (app/CLI/پنل)
و `tests/test_cooperation_module.py` در Commit دوم افتادند چون همان فایل‌ها با Hybrid
قاطی بودند. `reports/` همچنان فقط روی دیسک است و با `.gitignore` بیرون از Git می‌ماند.

## ۴. وضعیت لایهٔ امنیت انتشار (تازه اضافه‌شده در این تاریخ)

| کنترل | وضعیت | فایل |
|---|---|---|
| `.gitignore` سخت‌گیرانه | ✅ | `.gitignore` |
| `.gitattributes` (LF/CRLF/باینری) | ✅ | `.gitattributes` |
| فایل نمونهٔ بدون مقدار | ✅ | `.env.example` |
| اسکنر Secret (سه حالت) | ✅ آزمایش‌شده با کنترل مثبت | `scripts/security/scan_secrets.py` |
| Pre-commit hook | ✅ نصب‌شده در مخزن (نیازمند `core.hooksPath`) | `.githooks/pre-commit` |
| CI اسکن Secret | ✅ | `.github/workflows/secret-scan.yml` |
| پیکربندی Gitleaks | ✅ (Gitleaks روی ماشین مالک نصب نیست) | `.gitleaks.toml` |
| سیاست و رویهٔ Secret | ✅ | `SECURITY.md`, `docs/security/SECRET_MANAGEMENT.md` |

## ۵. نتیجهٔ بررسی‌های واقعی (این تاریخ)

| بررسی | نتیجه |
|---|---|
| اسکن Secret درخت کاری | پاک (پس از allowlist دقیق برای مقادیر جعلی تست) |
| اسکن Secret کل تاریخچه | ۲۷ commit / ۴۹۸ blob — هیچ `.env`، Session، کلید، DB یا بکاپ commit نشده بود |
| کنترل مثبت اسکنر | توکن جعلی کاشته‌شده → شناسایی و `exit 1` |
| تست کامل پروژه — اجرای اول این دور | ❌ `pytest tests` با `exit 3`: یک تست دسکتاپ زیر بار کند شد و سپس crash بومی `0x80000003` در thread وضعیت دسکتاپ (K-044) |
| تست کامل پروژه — اجرای دوم این دور | ✅ `pytest tests -v --tb=line` → **847 passed in 258.18s** (`exit 0`) — ۲۰۲۶-۱۲-۰۵ |
| تست کامل پروژه — اجرای سوم (پس از رفع K-043/K-044) | ✅ `pytest tests -v --tb=short` → **847 passed in 225.33s** (`exit 0`) — ۲۰۲۶-۱۲-۰۵؛ بدون شکست دسکتاپ و بدون crash |
| فایل‌های پرداخت + دسکتاپ پس از رفع K-043 | ✅ **23 passed in 8.95s** (`exit 0`) — دیگر تماس واقعی شبکه در تست نیست |
| شمارش تست با collect | `pytest tests --collect-only -q` → **847 tests collected in 0.35s** = ۷۸۲ تست در commit `d69c746` + ۶۵ تست هاب/تونل؛ همان عدد Badge README (اندازه‌گیری مجدد در ۲۰۲۶-۱۲-۰۵) |
| تست این دور — تونل | ✅ `pytest tests/test_tunnel_stream_settings.py tests/test_tunnel_xhttp.py` → **19 passed** (`exit 0`) |
| تست این دور — ربات مدیر | ✅ `pytest tests/test_admin_bot.py -v` → **19 passed in 530.79s** (`exit 0`) |
| تست این دور — هاب و مشتریان | ✅ `pytest tests/test_hub.py tests/test_hub_brand.py tests/test_control_panel.py tests/test_identity_login_ux.py tests/test_payment_flow.py` → **77 passed in 786.38s** (`exit 0`) |
| Ruff | ✅ `ruff check .` → **All checks passed** (`exit 0`) — K-035 بسته شد |
| Pre-commit hook در Commitها | ✅ هر سه Commit: «scan_secrets: clean (staged)» و «pre-commit: ok» |
| اسکن Secret پس از تغییرات | ✅ درخت کاری، staged و کل تاریخچه (۳۴ commit) پاک |
| بازبینی ایجنت — اسکن درخت کاری (۲۰۲۶-۱۲-۰۵) | ✅ `python scripts/security/scan_secrets.py --worktree` → «clean (work tree)» (`exit 0`) |
| بازبینی ایجنت — اسکن کل تاریخچه | ✅ `python scripts/security/scan_secrets.py --history` → «clean (git history)» (`exit 0`) |
| تست خرید درون‌رباتی (این بازبینی) | ✅ `pytest tests/test_subbot_purchase.py tests/test_payment_flow.py tests/test_sub_bots.py` → **48 passed** (`exit 0`)؛ `ruff check mpp tests scripts` سبز |
| زنجیرهٔ مهاجرت روی کپی دیتابیس واقعی | ✅ `initialize()` روی کپی `data/mpp.db`: `pending_versions` از `[2..28]` به `[]` رسید، نسخه `۲۸` شد و ستون `payment_receipts.source_account_id` ساخته شد؛ هیچ سطری حذف نشد. دیتابیس زندهٔ `data/mpp.db` هنوز `۲۳` است و `Database.init()` در اولین اجرا خودش بکاپ می‌گیرد و مهاجرت را اعمال می‌کند |

## ۶. آنچه **نباید** ادعا شود

- ⚠️ «لایهٔ Cloud همیشه سالم است» — کد Cloud در `cloud/` هست و منتشر شده، اما همگام‌سازی ۲۰۲۶-۱۲-۱۶ با خطای Worker (`HTTP 500 / 1101`) قطع بود؛ ریشه (سقف ۱۰۰ پارامتر D1) در ۲۰۲۶-۱۲-۱۷ رفع و Worker دوباره مستقر شد و لاگ `cloud sync ok` دارد (بخش ۲۶). با این حال Cloud جای ارسال واقعی/رسانه را نمی‌گیرد و پاسخ‌های وابسته به کامپیوتر در صف می‌مانند.
- ❌ «هاب در محیط واقعی دیده شده است» — فقط تست خودکار سبز است؛ روی ربات واقعی اجرا نشده (`VERIFIED` نیست).
- ❌ «همهٔ تست‌ها در CI سبز است» — آخرین اجرای محلی ملاک است، نه ادعا.
- ⚠️ **«ربات ۲۴ ساعته / همیشه روشن است» — فقط برای پاسخ‌های سبک لبه.** لایهٔ Cloud
  (Worker + D1 + صف + Heartbeat + Cron بازسازی وب‌هوک، نسخهٔ `138cd1e9…`) روی Cloudflare مستقر است
  و با خاموش بودن کامپیوتر وب‌هوک/`/start`/فهرست تعرفه‌ها/صف را نگه می‌دارد. اما ارسال واقعی، رسانه،
  MTProto، هوش مصنوعی و کارهای وابسته به ویندوز تا روشن شدن کامپیوتر در صف می‌مانند و اگر
  کامپیوتر خواب/خاموش باشد یا تونل `127.0.0.1:10808` بسته باشد، آن عملیات و گزارش روزانه انجام
  نمی‌شوند؛ Windows autostart/watchdog فقط بعد از ورود کاربر کمک می‌کند.
- ❌ «Gitleaks در CI اجرا می‌شود» — اسکنر داخلی اجرا می‌شود؛ Gitleaks فقط اگر نصب شود.

## ۷. قدم بعدی پیشنهادی

1. T-003: فعال‌سازی GitHub Secret Scanning + Push Protection از پنل (تنها کار باقی‌مانده از بدهی انتشار).
2. اجرای واقعی ربات و ارتقای هاب از `TESTED` به `VERIFIED` (شاهد: اجرا روی حساب مالک).
3. T-010: تصمیم مالک دربارهٔ سرویس Cloud پیش از هر کد Always-On.

## ۸. آخرین ارتقا — نسخهٔ UI (MPP Studio) — ۲۰۲۶-۱۲-۰۷

| سنجه | نتیجه (شاهد واقعی) |
|---|---|
| بیلد Studio | ✅ `python -m PyInstaller --noconfirm --clean packaging/studio.spec` → «Build complete»؛ `dist/MPP-Studio/MPP-Studio.exe` ≈۱۱٫۸MB (۱۳:۰۶) |
| hiddenimports | `mpp.hybrid` (auth/client/engine/jobs/service) و `mpp.admin.desktop` به `packaging/studio.spec` اضافه شد تا موتور ۲۴ساعته **داخل** Studio بالا بیاید |
| نصب | ✅ کپی merge از `dist/MPP-Studio/.` روی `%LOCALAPPDATA%\MultiPlatformPublisher`؛ `config/`، `data/`، `.env` و `logs/` دست‌نخورده ماندند |
| اجرا | ✅ `MPP-Studio.exe` (PID 16076) زنده ماند؛ `logs/studio-startup-error.log` ساخته نشد |
| قفل موتور | Studio مالک `Global\MultiPlatformPublisher` شد (CLI قبلی متوقف شد)؛ `mpp.log`: «sub-bot supervisor (re)started 5 bot(s)» |
| Heartbeat | ✅ `mpp cloud status` → `engine.state=online`، `age_seconds=22`، `internet=online`، `telegram=ok` (همان `engine_id` قبلی) |
| صف ابری | `done=56`، `failed=6`، `queued=0`، `leased=0` |
| آرم‌شدن ارسال در Studio | ✅ `packaging/studio.py` حالا مثل پنل Tk مقدار `live_confirmed` را از `first_run_armed` می‌خواند؛ پیش از این تغییر، موتور با «live sending is not confirmed» صفر ارسال داشت (K-056) |
| پروکسی/تونل | ✅ ریشهٔ مشکل: xray خود اپ نمی‌توانست `10808` را bind کند چون xray مالک (PID 17800) همان پورت را داشت. کانفیگ نصب‌شده: `socks_port=10808`، `http_port=10809`، `autostart=false`؛ تست واقعی SOCKS: `https://api.telegram.org` → **302 در ۱٫۹s** |
| وب‌هوک ربات‌ها | ✅ لاگ: «bot #2/#3/#5/#6/#7/#8 answers through the cloud webhook» — ثبت وب‌هوک از سمت موتور موفق شد (K-052 بسته) |
| صف محلی | `pending` از ۳۸۸٤ به **۳۸۸۲** رسید (pacing ۳۰s)؛ تحویل ۱۳۱۳/۱۳۱٤ → `needs_manager_review (PERMISSION_DENIED)` یعنی تماس واقعی تلگرام برقرار است ولی ربات در کانال مقصد ادمین نیست |

## ۸٫۱. تونل و پورت‌ها (۲۰۲۶-۱۲-۰۷)

| سنجه | مقدار |
|---|---|
| UI | صفحهٔ «شبکه و تونل» → ستون «اقدام» با دکمهٔ «انتخاب و اتصال» برای هر ردیف (بیلد ۱۳:۳۴) |
| پورت هستهٔ اپ | `[proxy] socks_port=11000`, `http_port=11001`, `autostart=false` |
| مسیر Bot API | `[telegram] proxy_url = socks5h://127.0.0.1:10808` (کلاینت خود مالک، PID 17800) |
| لیسنرهای فعال | 10808 → کلاینت مالک؛ 11000/11001 → هستهٔ xray اپ (پروفایل فعال) — **بدون تعارض** |
| وضعیت پروفایل‌ها | هر سه VLESS: تونل از 11000 برقرار می‌شود ولی به Telegram نمی‌رسد (`000`) → K-058 |
| وب‌هوک | هر ۶ ربات «answers through the cloud webhook» |

## ۸٫۲. اثبات ارسال واقعی (۲۰۲۶-۱۲-۰۸)

| سنجه | نتیجه (شاهد واقعی) |
|---|---|
| مسیر Bot API | `[telegram] proxy_url = socks5h://127.0.0.1:10808` در `config/settings.toml` (gitignored، خارج از مخزن) |
| اتصال | `getMe` هر دو ربات موفق (`@alinaziribot`، `@Aria_AutogaleryBot`) |
| دسترسی مقصدها | ۱۵۵ مقصد فعال × ۲ ربات → **۲۷۹** پاسخ `chat not found`؛ تنها **۱** مقصد ربات را عضو دارد |
| ارسال واقعی | تحویل `#144` → **`published`** با `remote_id` ثبت‌شده (مسیر کپی با override تستی `forward_mode="copy"`) |
| فوروارد واقعی | تحویل `#140`/`#142` → `failed (FORWARD_SOURCE_DELETED)`؛ پیام منبع حذف شده (K‑067) |
| مقصد دوم | تحویل `#145` → `needs_manager_review (PERMISSION_DENIED)`؛ ربات عضو گروه نیست |

## ۹. صف محلی و توقف موقت (۲۰۲۶-۱۲-۰۷)

| سنجه | مقدار واقعی |
|---|---|
| تحویل‌های `pending` | **۳۸۷۶** در ۴۴ Job و ۱۱۷ مقصد (همه `channel_post`) |
| محتوای قبل از ۵ دسامبر | **۲۵** تحویل از ۱۱ Job (۲۶ نوامبر تا ۴ دسامبر؛ ۱۵ مورد با `attempts=1`) |
| محتوای ۱۲-۰۶ و ۱۲-۰۷ | **۳۸۵۱** تحویل (۹۹٫۴٪ صف) |
| مقصد `mock` | ۴۳ تحویل به مقصد شمارهٔ ۱ (`platform=mock`) که هرگز منتشر نمی‌شود |
| `expires_at` در Jobها | هیچ‌کدام ست نشده → هیچ محتوایی خودکار منقضی نمی‌شود |
| ترتیب claim | `priority DESC, job.created_at ASC` → قدیمی‌ترین محتوا اول |
| پاک‌سازی (۱۳:۴۵) | بکاپ `mpp-20261207-101547-pre-queue-clean.enc`؛ ۵۹ تحویل به `stopped` (۲۵ قدیمی + ۴۴ mock با ۱۰ هم‌پوشانی)؛ دیگر هیچ `pending` قدیمی یا `mock` نمانده |
| وضعیت فعلی | `mpp resume` اجرا شد (`forwarding_paused=false`, `first_run_armed=true`)؛ تحویل‌ها claim می‌شوند ولی همه با `PERMISSION_DENIED` به `needs_manager_review` می‌روند → K-061 |
| وضعیت صف | `pending=3928`، `stopped=59`، `expired_in_review=1285`، `needs_manager_review=6` |

## ۱۰. زبان بصری تازهٔ UI (۲۰۲۶-۱۲-۰۷)

مالک دو منبع ظاهری داد: پوشهٔ طرح «TelFlow Enterprise» (۱۳ صفحهٔ HTML، تم سفید/آبی) و
سپس اسکرین‌شات یک اپ دسکتاپ هم‌خانواده با جملهٔ «اپ من باید این شکلی باشد». نتیجه: هر دو
سطح ظاهری به همان زبان رسیدند (ADR-009).

| سطح | چه تغییری کرد | شاهد واقعی |
|---|---|---|
| کنسول وب (`http://127.0.0.1:8765/`) | تم روشن سفید/آبی، بوم `#F8FAFC`، سایدبار تیرهٔ `#0F172A` با آیتم‌های حاشیه‌دار، ۱۳ گروه منو روی ۲۲ پنل، جستجوی سراسری `Ctrl+K`، ردیف KPI حالت‌های صف، لینک‌های درون‌صفحه با `hashchange` | اجرا روی سرور جعلی محلی (mock) و بررسی با DOM/گرفتن تصویر: `#queue` با کلیک گروه باز شد، `pane-queue` فعال، عنوان/زیرعنوان درست، بدون سرریز افقی و بدون خطای کنسول جز یک `ERR_CONNECTION_REFUSED` مربوط به سرور جعلی |
| MPP Studio (PySide6) | آبی `#2563EB`، بوم `#F1F5F9`، آیتم‌های حاشیه‌دار سایدبار با آیکون انتهای ردیف (`NavButton`)، کاشی توپُر کارت‌های آماری، اصلاح عرض میله‌های نمودار، شکستن نام برند، نوار عنوان بومی سرمه‌ای با `DwmSetWindowAttribute` | `pytest tests/test_studio_ui.py tests/test_studio_launcher.py tests/test_dashboard_ui_18_panels.py` → **45 passed in 7.61s**؛ رندر بدون‌نمایش (`WA_DontShowOnScreen`) به PNG بررسی شد |

**تأیید نشده (مهم):** پنجرهٔ واقعی Studio روی مانیتور مالک با این ظاهر دیده نشده؛ نوار عنوان
سرمه‌ای فقط روی ویندوزی که `DWMWA_CAPTION_COLOR` را می‌شناسد اعمال می‌شود (ویندوز ۱۱؛ در
ویندوز ۱۰ فقط حالت تیرهٔ نوار عنوان). بیلد تازهٔ `MPP-Studio.exe` ساخته و نصب نشده
(T-070). هیچ‌کدام از دکمه‌های کنسول وب در مرورگر واقعی تست نشده‌اند (T-071).

**تأیید نشده:** پنجرهٔ گرافیکی Studio با چشم دیده نشده (فقط پروسه، لاگ و heartbeat)؛ هیچ Job سنگینی با کامپیوتر **خاموش** اجرا نشده؛ تست خرید واقعی (T-050) و T-017 همچنان باز است.

## ۱۱. دانلودر لینک در ربات مدیر (۲۰۲۶-۱۲-۰۸)

قابلیت تازه و **فقط افزودنی**: مدیر یک لینک به ربات می‌فرستد و فایل را پس می‌گیرد.

| مورد | واقعیت |
|---|---|
| کد | `mpp/downloader.py` (ماژول مستقل، بدون جدول و بدون تماس با صف) |
| مسیرها | `/dl <url>`، `/mp3 <url>`، و هر لینکی که بدون دستور فرستاده شود |
| تنظیمات | `[downloader]` در `config/settings.toml`؛ پیش‌فرض `enabled=true`، `max_mb=50`، `keep_hours=12` |
| دانلود مستقیم | فایل `.jpg/.mp4/.mp3/.pdf/...` با یک GET جریانی و سقف حجم |
| دانلود از سایت | با `yt-dlp` (نصب‌شده: `2026.12.06`) و از همان تونل Bot API (`socks5h://127.0.0.1:10808`) |
| صدا | `/mp3` یا متن دارای «آهنگ/mp3» → `bestaudio`؛ با `ffmpeg` تبدیل mp3، بدون آن m4a |
| ارسال | `AdminBot.send_media` با multipart و روش درست (`sendVideo`/`sendAudio`/`sendPhoto`/`sendDocument`) |
| تست واحد | `pytest tests/test_downloader.py -q` → **14 passed** (بدون شبکه) |
| تست شبکه‌ای | PNG مستقیم ۱۸۴۸ بایت: `REAL_DOWNLOAD_OK`؛ آهنگ یوتیوب ۳٬۴۴۹٬۴۴۷ بایت: `REAL_SITE_DOWNLOAD_OK` |
| رگرسیون | `pytest tests/test_admin_bot.py -q` → **19 passed**؛ `ruff check mpp/` سبز |

**تأیید نشده:** آپلود واقعی فایل در چت تلگرام با چشم دیده نشده (T-072)؛ `ffmpeg` نصب نیست (K-068).
## ۱۲. پایداری همیشگی و ریشه‌یابی خاموشی (۲۰۲۶-۱۲-۰۸)

| مقصر | شاهد واقعی | وضعیت پس از اصلاح |
|---|---|---|
| پروکسی سیستم ویندوز در `urllib` | `urllib.request.getproxies()` روی این ماشین `127.0.0.1:8080` برمی‌گرداند؛ لاگ: ۷۹۷ بار `CloudClientError: /engine/sync unreachable: WinError 10061` و `hybrid engine cycle failed` | `CloudClient` با `direct_opener()` همیشه مستقیم به `workers.dev` می‌رود |
| heartbeat و claim در یک thread | ابر در ۱۷:۲۲ می‌گفت `engine_state=offline` و `engine_age_seconds=1367`، در حالی که `mpp.exe` (PID 17024) زنده بود و لاگ تا همان لحظه می‌نوشت | thread مستقل `hybrid-heartbeat`؛ `_watchdog` با وضعیت `stalled`؛ فایل `data/engine-alive.json` |
| جاب ادمین با `asyncio.run` | `mpp/hybrid/jobs.py` قبلاً برای هر update مدیر یک حلقهٔ asyncio تازه می‌ساخت و می‌توانست برای همیشه بلاک شود | `run_coroutine_threadsafe` روی حلقهٔ پولر با timeout ۱۲۰ ثانیه |
| ربات روی polling محلی | لاگ ۱۶:۳۱: `could not set the webhook for bot #2 (the required local tunnel listener is not reachable); local polling keeps running` | cron ابری `ensureWebhooks` روی Worker مستقر است (نسخهٔ `138cd1e9…`)؛ در مسیر سالم هشدار تکرار نمی‌شود و شکست واقعی هر ربات حداکثر هر ساعت یک بار ثبت می‌شود |
| خاموشی/ری‌استارت ویندوز | Event Log: `1074` در ۱۶:۲۲ و `6008`/`41` در ۱۲:۱۰ و ۶:۴۷ (shutdown غیرمنتظره) | watchdog هر ۵ دقیقه + Startup VBS موجود |

| مورد | واقعیت |
|---|---|
| watchdog | `scripts/windows/mpp-watchdog.ps1` (کپی در پوشهٔ نصب) + تسک `MPP-Watchdog` هر ۵ دقیقه |
| تست watchdog | اجرای دستی، PID قدیمی را به‌خاطر نداشتن breadcrumb ری‌استارت کرد (`logs/watchdog.log`) |
| تست واحد | `pytest tests/test_hybrid_engine.py tests/test_hybrid.py -q` → **18 passed**؛ `ruff check mpp tests` سبز |
| تست ابر | `node --test` در `cloud/` → **17 passed** (شامل دو تست تازهٔ cron/وب‌هوک) |
| بکاپ | `data/backups/mpp-20261208-175829-before-alwayson.db` (۵٬۸۰۴٬۰۳۲ بایت، `integrity_check=ok`) |
| تأییدنشده | deploy ابری و تست «موتور خاموش + پاسخ ربات» تا پایان این جلسه انجام نشد/دیده نشد |

---

## ۱۳. پنل مدیریت داخل ربات بدون کامپیوتر (۲۰۲۶-۱۲-۰۸)

| پرسش | پاسخ واقعی امروز |
|---|---|
| پنل کجاست؟ | `cloud/src/admin.js` در Worker؛ `/start` ربات مدیر و همهٔ `adm:*` از D1 پاسخ می‌گیرند |
| دسترسی | فقط `telegram.admin_ids` (همان مالک) و فقط روی ربات مدیر (`config.manager`) — تست غیرمالک در `cloud/test/admin.test.mjs` |
| خواندن‌ها | وضعیت سامانه، مشتری‌ها (فهرست/جزئیات)، تعرفه‌ها، پرداخت، صف ابر، تأییدها، لینک ربات‌ها، مقاصد — همه از D1 |
| نوشتن‌ها | تعلیق/فعال/تمدید مشتری، قیمت/مدت/فعال‌بودن تعرفه، کارت پرداخت: اعمال فوری در D1 + جاب `admin_command` برای اعمال محلی (`mpp/hybrid/commands.py`) |
| تأیید رسید | از فهرست جاب‌های `bot_update` با عکس + تصمیم صف‌شده (`receipt_decide`) که موتور روی جدیدترین رسید در انتظار همان مشتری اعمال می‌کند |
| بخش‌های محلی‌مانده | تونل، ورود اکانت، هوش مصنوعی، کانال اجباری، Kill-Switch، بروزرسانی، ربات‌ساز (K-073، T-079) |
| مقاصد | عمداً بدون `chat_id` در ابر (ADR)؛ فقط شمارش پست‌های در انتظار و توضیح (K-073/T-082) |

شاهدهای اجرا:

| مورد | شاهد |
|---|---|
| نسخهٔ ابر | `wrangler deploy` → `1e4c8e46-6947-4b24-98ce-1d746d9e5fee`؛ مهاجرت `0002_admin_state.sql` روی D1 ریموت |
| نسخهٔ موتور | `dist/MPP/mpp.exe` ۱۹٬۵۱۶٬۷۵۴ بایت، نصب‌شده با همان `sha256 db2244c8…`، PID 9052، `hybrid engine started` ۱۹:۳۴ |
| سنجش قبل | موتور خاموش + ۱۸ بروزرسانی واقعی وب‌هوک: هیچ پاسخی از ابر؛ `bot_events` بدون تغییر `answered` |
| پنل با موتور روشن | ۵ تپ (`/start`, `adm:cu:0`, `adm:q:0`, `adm:pay`, `adm:lk`) → `answered` از ۱۸ به ۲۳، صفر جاب تازه |
| پنل با موتور خواب | ۴ تپ دیگر (`/start`, `adm:cu:0`, `adm:pl:p:*` + متن قیمت) → `answered` از ۲۳ به ۲۷ و فقط یک جاب `admin_command` |
| مسیر اعمال | همان جاب پس از روشن شدن موتور `state=done`، `result_json={"code":"basic","price_toman":4000000}` |
| تست خودکار | `node --test` → ۲۴ passed؛ `pytest` (۳ فایل hybrid) → ۲۶ passed؛ `ruff` سبز |
| بکاپ | `data/backups/mpp-20261208-193111-before-cloud-admin.db` (۵٬۸۱۶٬۳۲۰ بایت، `integrity_check=ok`) |
| تست نشده | کلیک دستی روی دکمه‌های تلگرام توسط مالک؛ فقط بروزرسانی واقعی وب‌هوک از طرف سرور تست شد |

---

## ۱۴. لینک‌های همکاری از ابر (۲۰۲۶-۱۲-۰۸)

| پرسش | پاسخ واقعی امروز |
|---|---|
| کاربر چه می‌بیند؟ | با «همکاری با ما» فقط یک لینک + یک جملهٔ راهنما + دکمهٔ کپی؛ بدون کد تخفیف، بدون ۵ گروه |
| کدام دکمه‌ها؟ | `h:help`، `h:join`، `h:more`، `co:*` و متن «همکاری با ما» و `/help_us` و `/gift` — همه در لبه |
| تحویل چگونه است؟ | `UPDATE … WHERE assigned_user_id=''` اتمیک؛ هر کاربر همیشه لینک خودش؛ آزاد نمانده → پیام + اعلان به `admin_ids` |
| پنل | «🤝 لینک‌های همکاری»: شمارندهٔ «مانده»، افزودن/ویرایش/حذف/فعال‌غیرفعال/جابه‌جایی، وضعیت تحویل و تعداد دست‌دادن |
| نرمال‌سازی | `t.me/+hash`، `+hash`، `t.me/<bot>?startgroup=…`، `mybot?startgroup=1` → همه با `https://`؛ ورودی نامعتبر رد می‌شود |
| کامپیوتر لازم است؟ | نه؛ خواندن/تحویل/نوشتن همه در D1 — جداول `coop_links` و `coop_deliveries` |

شاهدهای اجرا:

| مورد | شاهد |
|---|---|
| نسخهٔ ابر | `wrangler deploy` → `966d8a33-8b85-4267-b04d-d1fa39a09d63`؛ مهاجرت `0003_coop_links.sql` (۱۴ جدول) |
| نسخهٔ موتور | `dist/MPP/mpp.exe` ۱۹٬۵۱۶٬۶۶۵ بایت، نصب‌شده با همان `sha256 c2f677de…`، PID 7720، `hybrid engine started` ۲۰:۱۱ |
| سناریوی واقعی با موتور `stale` | ۳ لینک اضافه شد؛ `1001→+CoopLink01`، `1002→+CoopLink02`، مالک→`coopbot?startgroup=1`؛ تپ دوبارهٔ `1001` همان لینک؛ نفر چهارم `+لینک آزاد نیست` و اعلان به مالک |
| اعداد | `coop_links`: ۳ ردیف با `deliveries` ۴/۲/۲؛ `coop_deliveries`: ۸ ردیف؛ `bot_events.answered`: از ۲۷ به ۴۸ |
| صفر جاب تحویل | هیچ `admin_command`/`bot_update` از مسیر تحویل ساخته نشد؛ سه `bot_update` که از فرستادن دوبارهٔ متن تست ساخته شد، `TEST_ARTIFACT` شدند |
| پاک‌سازی | لینک‌های تستی از D1 پاک شدند (`coop_links` = 0) تا مالک با دادهٔ واقعی شروع کند |
| تست خودکار | `node --test` → ۳۲ passed؛ `pytest` (۳ فایل) → ۳۷ passed؛ `ruff` سبز |
| بکاپ | `data/backups/mpp-20261208-200521-before-coop-links.db` (۵٬۸۴۰٬۸۹۶ بایت، `integrity_check=ok`) |
| تست نشده | تحویل واقعی به یک کاربر واقعی (شناسه‌های تستی تلگرام آن‌ها را رد می‌کند) و پذیرش `copy_text` توسط کلاینت واقعی |

---

## ۱۵. استارت خودکار ویندوز (۲۰۲۶-۱۲-۰۸)

| پرسش | پاسخ واقعی امروز |
|---|---|
| چه چیزی با بوت اجرا می‌شود؟ | تسک `MPP-Autostart` (AtLogOn، تأخیر ۷۵ ثانیه، InteractiveToken، Limited، `IgnoreNew`) → `mpp-autostart.ps1` |
| تونل؟ | اگر `127.0.0.1:10808` گوش ندهد، v2rayN را باز می‌کند و تا ۹۰ ثانیه منتظر می‌ماند؛ بعد موتور را بالا می‌آورد |
| موتور دوم؟ | هرگز: پروسهٔ زنده + breadcrumb تازه (`<120s`) → «nothing to do» |
| VBS استارتاپ | به همان اسکریپت وصل شد با تأخیر ۹۰ ثانیه (تور اطمینان، نه مسیر موازی) |
| watchdog | تسک پنج‌دقیقه‌ای با `Next Run Time` واقعی؛ موتور مرده را برمی‌گرداند |
| لاگ‌ها | `%LOCALAPPDATA%\MultiPlatformPublisher\logs\autostart.log` و `watchdog.log` |

شاهدهای اجرا:

| مورد | شاهد |
|---|---|
| رجیستری تسک | XML: `<Delay>PT1M15S</Delay>`، `MultipleInstancesPolicy IgnoreNew`، `StartWhenAvailable true`، `LogonType InteractiveToken` |
| اجرای واقعی | `schtasks /run /tn MPP-Autostart` با موتور خاموش → `autostart.log`: «started the engine (logon autostart)»، PID 8808، `engine_state=online` |
| بدون تکرار | اجرای دوم → «engine already running (pid 8808, heartbeat 7s) - nothing to do» و تعداد پروسه ۱ |
| تونل بسته | با پورت ساختگی: «tunnel port 10899 is closed and … was not found» → «still closed after 6s» → موتور بالا آمد |
| watchdog | کشتن موتور + `schtasks /run /tn MPP-Watchdog` → «started the engine (process was not running)»، `/health` online |
| تست tsp | `node --test` → ۳۴ passed؛ `pytest` (۳ فایل) → ۳۷ passed؛ `ruff` سبز |
| محدودیت | تسک برای کاربر `ali` است و فقط بعد از ورود به ویندوز اجرا می‌شود (DPAPI) |

---

## ۱۶. دور امنیتی (۲۰۲۶-۱۲-۰۸، شب)

| مورد | وضعیت | شاهد |
|---|---|---|
| escape پیام‌های HTML | از قبل درست بود؛ حالا قفل شده | `tests/test_html_escaping.py` (۳ تست) |
| خطاهای بی‌صدا | ۵۵ بلوک حالا `log.debug(exc_info=True)` دارند | `scripts/dev/annotate_silent_excepts.py` + diff |
| تسک‌های بی‌ارجاع | `_tunnel_task` تسک را نگه می‌دارد و خطا را warning می‌کند | `mpp/admin/control_panel.py` |
| جاب‌های `done` | cron حذف بعد از ۷ روز | تست prune در `cloud/test/worker.test.mjs` |
| اعلان «لینک آزاد نیست» | حداکثر ۱ در ساعت با نشانهٔ `bot_events.kind='coop_empty'` | تست throttle در `cloud/test/coop.test.mjs` |
| عدد تست | pytest **958** / node **36** / ruff سبز | اجرای همین دور |

ورژن ابری این دور: `45fdaadf-c1d7-4229-9a2c-1accdf94e8bc`.

---

## ۱۷. گزارش‌های مالک (۲۰۲۶-۱۲-۰۸، شب دوم)

| پرسش | پاسخ واقعی |
|---|---|
| تونل قطع شد، مالک کجا می‌فهمد؟ | چت مالک (فقط `admin_ids`) با پیام «🔌 تونل قطع است»: پورت، ساعت شروع، تعداد ارسال معطل، و کار لازم (v2rayN) |
| چند بار تکرار می‌شود؟ | حداکثر یک‌بار هر ۳۰ دقیقه + یک پیام «✅ تونل برگشت» پس از وصل شدن |
| از کدام مسیر فرستاده می‌شود؟ | مستقیم به Bot API بدون پروکسی (چون همان تونل خراب است)؛ اگر آن هم نشد → `log.warning` و `hybrid.status()["tunnel"]` در `/status` |
| چه چیزی «خطای تونل» حساب می‌شود؟ | `WinError 10061`، `ConnectionRefusedError`، timeout، `URLError` تو در تو، یا متن حاوی socks/proxy — نه ۴۰۱/۴۰۳/توکن اشتباه |
| خلاصهٔ روزانه کِی می‌آید؟ | ساعت ۹ تهران (پیش‌فرض)، یک‌بار در روز؛ با `MPP_DIGEST_HOUR`/`MPP_DIGEST_TZ_MINUTES` عوض می‌شود |
| اگر موتور خاموش بود؟ | با اولین اجرای موتور بعد از آن ساعت می‌رود (نشانه در `data/ops/daily-digest.json`) |
| کپشن بلند؟ | `branding.fit_html` در مرز تگ/entity می‌برد و تگ باز را می‌بندد (K-085 بسته شد) |

اتصال: یک خط در `_maintenance_loop` (`mpp/app.py`) → `mpp.ops.report.run_due_report`.

---

## ۱۸. عیب‌یابی استارت خودکار (۲۰۲۶-۱۲-۰۹) — «بعد از بوت موتور بالا نمی‌آید»

بخش ۱۵ را در دو مورد اصلاح می‌کند: مسیر واقعیِ اجرا در Startup folder است، نه تسک.

| پرسش | شاهد واقعی امروز |
|---|---|
| آخرین بوت ویندوز | `Kernel-General/12` → ۲۰۲۶-۱۲-۰۸ **۱۶:۳۰:۰۰**؛ از آن تا امروز ۰۹:۳۰ بوت دیگری نبوده |
| تسک `MPP-Autostart` | فایل `C:\Windows\System32\Tasks\MPP-Autostart` ساخته‌شده **۲۰:۳۴** همان روز → **بعد از** آن بوت. یعنی این تسک هرگز در یک بوت واقعی اجرا نشده |
| تریگر/پرینسیپال | `AtLogOn` + `PT1M15S`، `LogonType=Interactive`، `RunLevel=Limited`، `RestartCount=0` (بدون retry) |
| Last Run Result | `0x0` در ۲۰:۵۶ (اجرای دستی/تست)، `NextRun` خالی |
| Startup folder | `%APPDATA%\...\Startup\MultiPlatformPublisher.vbs` (۹۰ ثانیه صبر، بعد `mpp-autostart.ps1`) — بدون admin کار می‌کند |
| Run key | هیچ ورودی MPP در `HKCU`/`HKLM` نیست (درست است؛ مسیر رجیستری استفاده نمی‌شود) |
| ورود خودکار ویندوز | `AutoAdminLogon` خالی است → تا وقتی مالک وارد نشود هیچ موتوری بالا نمی‌آید |
| کلید دیتابیس | `data/keys/master.key` با هدر DPAPI (`01 00 00 00 d0 8c 9d df …`) → تسک «بدون لاگ‌ون» نمی‌تواند قفل را باز کند |
| ترتیب شروع در بوت ۱۶:۳۰ | لاگ‌ون ۱۶:۳۰:۱۷ → موتور ۱۶:۳۰:۵۳ → `WinError 10061` و «webhook … tunnel listener not reachable» در ۱۶:۳۰:۵۵؛ v2rayN فقط ۱۷:۰۰:۴۲ بالا آمد |
| Windows Task Scheduler Operational log | خالی است (این لاگ به‌طور پیش‌فرض خاموش است) |

### علت‌های واقعی (هر سه با شاهد)

1. **زنجیرهٔ ثبت‌شده در بوت اجرا نشده است.** تسک ۴ ساعت بعد از آخرین بوت ساخته شد؛ تنها اجرای بوت (۱۶:۳۰:۵۳) از VBS قدیمی Startup بود که فقط `mpp.exe` را بالا می‌آورد و تونل را نمی‌شناخت.
2. **موتور قبل از تونل بالا می‌آید.** در همان بوت: موتور ۱۶:۳۰:۵۳، v2rayN ۱۷:۰۰:۴۲؛ با `[proxy] required=true` همهٔ ارسال‌ها تا آن لحظه بسته بود.
3. **watchdog موتور سالم را می‌کشت.** breadcrumb (`data/engine-alive.json`) فقط پس از یک چرخهٔ کامل نوشته می‌شد؛ `sync()` اولیه در همان thread بود و شش وب‌هوک با تایم‌اوت ۴۵ ثانیه‌ای، شروع را ۴–۵ دقیقه عقب می‌انداخت. شاهد: `watchdog.log` ری‌استارت‌های ۱۷:۵۵/۱۸:۰۴/۱۸:۱۳/۱۸:۲۳/۱۸:۳۳/۱۸:۴۹ با «no cycle breadcrumb after 516–601s» و امروز `hybrid engine stalled: no completed cycle for 110s` تا `recovered after 174s`.

### تغییرهای این دور

| فایل | تغییر |
|---|---|
| `mpp/hybrid/engine.py` | `sync()` اولیه با `_schedule_sync()` (thread جدا) جایگزین شد؛ حلقه از ثانیهٔ اول breadcrumb می‌نویسد و watchdog دیگر موتور سالم را نمی‌کشد |
| `tests/test_hybrid_engine.py` | تست تازه: `test_a_slow_first_sync_never_blocks_the_engine_loop` |
| `scripts/windows/mpp-autostart.ps1` | پس از شروع، تا ۹۰ ثانیه وجود پروسه را تأیید می‌کند و اگر بالا نیامد `exit 1` می‌دهد (تا retry معنا پیدا کند)؛ انتظار تونل ۱۲۰ ثانیه |
| `scripts/windows/register-autostart-task.ps1` | تریگر `AtStartup+60s` و `AtLogOn+45s`، `RestartCount=3` هر ۲ دقیقه، cwd مطلق، `IgnoreNew`، `StartWhenAvailable` |

### راستی‌آزمایی امروز (بدون reboot)

| مورد | شاهد |
|---|---|
| استارت سرد از همان VBS که ویندوز اجرا می‌کند | PID 18480 کشته شد → `wscript` روی `Startup\MultiPlatformPublisher.vbs` → ۰۹:۱۹:۱۵ PID **23836**، لاگ `started the engine (logon autostart), pid 23836` |
| بدون موتور دوم | اجرای دوبارهٔ تسک → `engine already running (pid 23836, heartbeat 5s) - nothing to do`؛ فقط یک پروسه |
| ماندگاری | PID 23836 از ۰۹:۱۹ تا ۰۹:۳۰ زنده؛ `engine-alive.json` تازه (هر ~۳۵ ثانیه) |
| مسیر زنده | `mpp.log`: `telegram bot API via proxy socks5h://127.0.0.1:10808`، polling مدیر فعال، تحویل ۳۱۵۴–۳۱۵۷ واقعاً به تلگرام رسید (`needs_manager_review / PERMISSION_UNKNOWN` — مشکل دسترسی مقصد، نه استارت) |
| watchdog | از ۰۹:۱۹ تا ۰۹:۳۰ هیچ ری‌استارتی ثبت نکرد |
| تست | `pytest tests/test_hybrid_engine.py` → **۱۱ passed**؛ `ruff` سبز |
| بیلد نصب‌شده (T-097) | ۱۰:۴۰ `dist/MPP/mpp.exe` (`sha256 9e9a7085…`, ۱۹٬۵۳۹٬۰۷۳ بایت) روی نصب کپی شد؛ بکاپ `logs/app-backup-20261209-103934` (`c2f677de…`) |
| استارت با بیلد تازه | ۱۰:۴۳:۰۶ `wscript` روی `Startup\MultiPlatformPublisher.vbs` → ۱۰:۴۴:۳۸ PID **14864**، لاگ `started the engine (logon autostart), pid 14864`؛ وب‌هوک ۸ ربات تا ۱۰:۴۴:۵۲؛ تحویل ۳۲۳۹ |
| watchdog با بیلد تازه | چرخه‌های ۱۰:۴۵ و ۱۰:۵۰ بدون ری‌استارت؛ آخرین خط `watchdog.log` همان ۱۰:۴۰:۰۳ (قتل دستی قبلی) |
| **تست‌نشده** | بوت واقعی ویندوز (T-099)؛ `mpp autostart status` هنوز `command` را خراب چاپ می‌کند (K-090 / T-098) |


---

## ۱۹. فاز ۴ — مرکز فرماندهی عضویت در کنسول وب (۲۰۲۶-۱۲-۱۰)

| پرسش | پاسخ واقعی امروز |
|---|---|
| کجاست؟ | همان کنسول وب `127.0.0.1:8765`؛ منوی ۱۴ «مرکز فرماندهی عضویت» با ۷ صفحه |
| چند پنل؟ | **۲۹** (۲۲ قبلی + ۷ تازه)؛ هیچ پنل قبلی حذف یا تغییر نام نشد |
| کد | `mpp/membership_center.py` (تازه)، `mpp/dashboard.py`، `mpp/dashboard_ui.py`، `mpp/cooperation/service.py`، `mpp/platforms/bot_admin.py` |
| داده | `GET /api/membership?view=summary\|bots\|groups\|matrix\|tasks\|analytics\|errors\|helper` روی `coop_*` و `bot_group_memberships` |
| نوشتن | `POST /api/console/membership-*` (ربات: افزودن/نام/فعال‌غیرفعال؛ گروه: ویرایش/فعال‌غیرفعال؛ مأموریت: آزادسازی/تخصیص مجدد/تأیید/رد) |
| تماس با تلگرام | هیچ اکشن Bot API بدون تیک اجازهٔ مالک اجرا نمی‌شود؛ پاسخ: «اجرا نشد — نیاز به اجازهٔ مالک» |
| مهاجرت | لازم نشد؛ روی دیتابیس واقعی هیچ مهاجرتی اجرا نشد |
| تست | `pytest tests -q` → **۱۰۳۷ تست، ۰ شکست** (`exit 0`)؛ فایل تازه → **۱۶ passed**؛ `ruff check .` پاک؛ `compileall` → `exit 0` |
| تست دستی | سرور واقعی + Browser panel: هفت صفحه رندر شد، توست گیت اجازه و تغییر فعال/غیرفعال دیده شد، بدون خطای کنسول |
| **تأییدنشده** | اجرا روی دیتابیس واقعی مالک (T-107) و هر تماس واقعی Bot API (T-106) — K-096 |
| **تست‌نشده** | بوت واقعی (reboot انجام نشد) و بیلد نصب‌شده: `mpp.exe` نصب‌شده هنوز کد قدیمی `engine.py` را دارد (T-097) |

---

## ۲۰. فاز ۵ — هوش و خودکارسازی عضویت (۲۰۲۶-۱۲-۱۲)

| پرسش | پاسخ واقعی امروز |
|---|---|
| برنچ | `feat/mpp-phase5-intelligence` (worktree جدا، پایه `9fd6d8c`) |
| دامنه | فقط ۱۵ گروه دارای لینک دعوت (از ۱۳۹)؛ کلید `domain_invite_only` پیش‌فرض روشن |
| کد | `mpp/cooperation/scope.py`، `audit.py`، `watch.py`، `automation.py`، `reputation.py`؛ `membership_center.py`، `dashboard_ui.py`، `dashboard.py`، `app.py`، `service.py` |
| داده | مهاجرت ۳۴ → جدول `membership_audit_logs`؛ `SCHEMA_VERSION = 34` |
| پنل | **۳۰** پنل؛ تازه: `mcc-control` («کنترل و هوش») + فیلتر «فقط دارای لینک دعوت» |
| API | ویوهای `control`, `health`, `reputation`, `audit`, `recovery`؛ اکشن‌های `membership-health-scan/reconcile/recovery-apply/assign-group/assign-due/switch/emergency-stop` |
| اسکن واقعی | روی **کپی** دیتابیس: ۱۵ گروه، ۷ ربات، ۱۰۵ بررسی؛ همه `unknown` با کد `URLError` (پروکسی خاموش) — K-098 (بعداً در ۲۰۲۶-۱۲-۱۷ با پروکسی روشن روی دیتابیس زنده حل شد؛ بخش ۲۶) |
| تست | `pytest tests -q` → ۱۰۵۸ جمع‌آوری، ۱۰۵۷ سبز، ۱ شکست زمان‌سنجی نامرتبط؛ فایل تازه → **۲۱ passed**؛ ruff پاک؛ `compileall` → `exit 0`؛ `scan_secrets --worktree` clean |
| **انجام‌شده ۲۰۲۶-۱۲-۱۷ / تأییدنشده** | نتیجهٔ واقعی عضویت در بخش ۲۶ ثبت شد (۶۶۲ بررسی، همه `missing`؛ ۱۰ گروه `needs_review`، ۱۲۹ `waiting`). بازبینی چشمی پنل تازه در مرورگر هنوز تأیید مالک را می‌خواهد (T-109) |

---

## ۲۱. فاز ۶ — اتصال به فورواردر و حساب مشتری (۲۰۲۶-۱۲-۱۲)

| پرسش | پاسخ واقعی امروز |
|---|---|
| کد | `mpp/cooperation/boundary.py`، `mpp/cooperation/integration.py`، گارد در `mpp/customers/service.py` |
| مرز | انتخاب گروه مشتری، گروه همکاری را رد می‌کند (`skipped_cooperation`)؛ لینک تکی خطا می‌دهد |
| دادهٔ واقعی (کپی) | ۱۳۹ گروه همکاری، ۱۵ در دامنه، ۱۳۹ در استخر قدیمی، ۰ گروه مشتری، ۰ تخلف |
| اتصال | ویو `?view=integration` + کارت پنل: مشتری/سهمیه/پیوند همکار/ربات/خطا/دو کلید توقف |
| جدول‌های قدیمی | `helpers`=۲، `helper_tasks`=۱۰ روی کپی؛ بدون نوشتن (تست سورس + تست شمارش) |
| ماندگاری | تست بستن/بازکردن اپ: تعداد ردیف‌ها و تنظیم‌ها برابر |
| تست | فایل فاز ۶ → **۱۴ passed** |
| **تأییدنشده** | دیدن کارت پنل در مرورگر؛ اجرای گارد روی دیتابیس واقعی (فقط کپی) |

---

## ۲۲. فاز ۴ و ۵ روی برنچ یکجا (۲۰۲۶-۱۲-۱۴)

| پرسش | پاسخ واقعی امروز |
|---|---|
| برنچ | `feat/mpp-phase4-5-2026-12-13` در worktree `E:\Work\tg-phase4-5-2026-12-13`؛ فاز ۲ و ۳ merge شده |
| گیت schema | `MembershipCommandCenter.schema_state()`: با schema 31 پیام «دادهٔ این بخش موجود نیست (schema 31)» و `available: false`؛ هیچ صفر جعلی |
| رهگیری | `membership_action` هر اکشن پنل را در `membership_audit_logs` با `dashboard:<name>` ثبت می‌کند (انجام‌شده و ردشده) |
| گروه تازه | اکشن `group-add` + فرم «گروه تازه»؛ ذخیره در `coop_groups`، تکراری رد، بدون تماس تلگرام |
| وزن‌ها | هفت وزن `w_*` با نوع `float` در Configuration Center قابل تنظیم‌اند |
| دستهٔ اسکن | `health_batch_groups` (پیش‌فرض ۱۰)؛ قدیمی‌ترین بررسی اول می‌آید، پس یک پاس ساعت‌ها طول نمی‌کشد |
| تست | `pytest tests` بدون `--deselect` → **۱۰۶۳ passed، ۱ skipped، ۲۰۶.۰۶s، exit 0**؛ ruff پاک؛ `scan_secrets --worktree` clean |
| **تأییدنشده** | دیدن UI در مرورگر، هر تماس واقعی Bot API |

---

## ۲۳. فاز ۶ تا ۸ و مهاجرت دیتابیس واقعی (۲۰۲۶-۱۲-۱۴)

| پرسش | پاسخ واقعی امروز |
|---|---|
| برنچ | `feat/mpp-phase6-8-integration` در worktree `E:\Work\tg-phase6-8-2026-12-14` (پایه `abd277b`) |
| مرز فاز ۶ | `mpp/cooperation/boundary.py` + گارد در `mpp/customers/service.py`؛ روی کپی واقعی: ۱۴۲ مقصد، ۱۳۹ گروه همکاری، ۱۳۹ ردیف استخر قدیمی، ۰ مقصد متعلق به مشتری، ۰ تخلف |
| اتصال | `mpp/cooperation/integration.py` (خواندنی) + ویو `integration` و کارت پنل؛ `helpers`/`helper_tasks` فقط خوانده می‌شوند |
| دیتابیس واقعی | **schema 34**؛ ۷۲ جدول؛ ۳۸٫۴۰۶ ردیف؛ `coop_groups`=۱۳۹، `destinations`=۱۴۲، `customers`=۳، `deliveries`=۷۴۰۳ |
| بکاپ پیش از مهاجرت | `%LOCALAPPDATA%\MultiPlatformPublisher\data\backups\mpp-pre-migration-20261214-195012.db` |
| تست | `pytest tests` بدون `--deselect` → **۱۰۶۳ passed، ۱ skipped، ۲۵۴.۱۳s، exit 0**؛ ruff exit 0؛ `scan_secrets --worktree` clean |
| رگرسیون فورواردر | روی کپی واقعی با آداپتور جعلی: `forwarded: 1`، `sent: 0`، `published` |
| **تأییدنشده** | دیدن پنل در مرورگر (T-113)؛ هر تماس واقعی Bot API (T-106)؛ روشن‌کردن `auto_reassign` و اسکن دوره‌ای |


---

## ۲۴. فاز ۸ — ممیانی نهایی و بستهٔ تحویل (۲۰۲۶-۱۲-۱۴)

| پرسش | پاسخ واقعی امروز |
|---|---|
| برنچ و کامیت | `feat/mpp-phase6-8-integration` در worktree `E:\Work\tg-phase6-8-2026-12-14`؛ پایه `2a16bb6` |
| گزارش فاز ۸ | `docs/reports/mpp-phase8-2026-12-13.md` — جدول ۱۷ بند: **۱۲ PASS، ۰ FAIL، ۵ BLOCKED** |
| اسکریپت snapshot | `scripts/phase8/delivery_snapshot.py` (فقط‌خواندنی، `mode=ro`، بدون شبکه) |
| تست کامل برنچ | `pytest tests -o addopts="" -q -p no:cacheprovider` → **۱۰۶۳ passed، ۱ skipped، ۸۰۷٫۲۸s، exit 0** |
| تست هدفمند همکاری/عضویت | ۹ فایل، **۱۴۳ تست**، exit 0 |
| Lint و کامپایل | `ruff check .` exit 0 · `compileall mpp tests scripts` exit 0 |
| اسکن Secret | `--worktree` و `--staged` → clean، exit 0 |
| Snapshot روی کپی `mpp.db` | schema هدف ۳۴ / اعمال ۳۱ · ۳ ربات · ۴ اکانت · ۱۵۷ مقصد (۱۵۶ فعال) · ۱۵۴ گروه همکاری · ۰ بررسی عضویت |
| جداسازی | `separation_report`: ۰ تخلف، `clean: true`؛ ۱۵۴ ردیف `helper_pool`، ۰ مقصد مشتری |
| **تأییدنشده** | اسکن واقعی Bot API (T-106/T-108)، دیدن پنل (T-109)، فوروارد واقعی (T-114)، اجرا روی دیتابیس واقعی (T-113) |
| نکته | روی کپی مخزن هیچ گروه همکاری `invite_link` ندارد (`coop_in_domain=0`) — همان K-097 |

> **۲۰۲۶-۱۲-۱۵ (مدیر):** شاخهٔ `feat/mpp-phase6-8-integration` در `main` ادغام شد
> (`816260b`) و یک اصلاح کوچک در `reject_group` (`8f5a0f5`). تداخل فازهای ۴ تا ۸ با
> دانلودر و ماژول همکاری محلی حل شد و `reject_group`، `finish_flow` و `rejected_view`
> سازگار با تست‌های محلی اضافه شدند. اجرای کامل `pytest tests` روی همین درخت کاری:
> **1111 passed در ۹۰۵ ثانیه، exit 0**. `ruff check .`: همه پاک. مهاجرت دیتابیس واقعی
> قبلاً روی schema 34 انجام شده و بکاپ `pre-migration-20261214-195012.db` موجود است.
> تست واقعی تلگرام (اسکن عضویت و فوروارد) بدون اجازهٔ مالک (T-106) و تونل ۱۰۸۰۸ اجرا نشد.

> **۲۰۲۶-۱۲-۱۵ (تکمیل نهایی):** اسکریپت فقط‌خواندنی
> `scripts/real_telegram_preflight.py` اضافه شد و برنامهٔ تست واقعی در
> `docs/reports/mpp-real-telegram-test-plan-2026-12-15.md` ثبت شد. خروجی پیش‌بررسی روی نصب
> فعلی: `READY_FOR_REAL_TEST=NO` — تونل `127.0.0.1:10808` بسته است، بیلد نصب‌شده
> (۲۰۲۶-۱۲-۱۰) از سورس تازه‌تر عقب است و `exam_url` خالی است. بیلد تازهٔ `dist/MPP/mpp.exe`
> در ۲۰۲۶-۱۲-۱۵ ساخته شد (`BUILD_EXIT=0`) ولی **روی نصب کپی نشد** چون برنامه در حال
> اجراست. تست هدفمند این دور: ۷۲ passed، exit 0.
> **بیلد اینستالر:** `dist/MPP-Setup-3.0.0.exe` هم در ۲۰۲۶-۱۲-۱۵ ساخته شد
> (۱۲۷٫۵ مگابایت، `INSTALLER_EXIT=0`). نصب سایلنت انجام نشد چون نیاز به بستن
> برنامهٔ در حال اجرا دارد و کار مالک است.

---

## ۲۵. دور تکمیل و پایداری (۲۰۲۶-۱۲-۱۶)

| پرسش | پاسخ واقعی امروز |
|---|---|
| خط مبنای تست | `pytest tests -q -rA` → **۱۱۱۹ passed، ۰ failed، exit 0** (پیش از تغییرات: exit 0)؛ `ruff check .` → exit 0 |
| تست هدفمند پس از تغییرات | `test_hybrid` + `test_hybrid_engine` + `test_ops_report` + `test_plans_and_daily_quota` + `test_membership_engine_migration` + `test_hardening_p0_p1` → exit 0؛ تست‌های UI (۵ فایل) → **۹۹ passed**، exit 0 |
| همگام‌سازی ابر | ریشهٔ ۲۱۵۰ خطای `CloudClientError` در لاگ: پس از هر شکست، `last_sync_at` به‌روز نمی‌شد و حلقهٔ ۳ ثانیه‌ای هر بار دوباره تلاش می‌کرد. حالا `last_sync_attempt_at` + backoff (۳۰s×۲^n تا ۹۰۰s) + یک هشدار در هر ۱۰ دقیقه؛ در صورت شکست DNS، یک بار از پروکسی تنظیم‌شدهٔ تلگرام امتحان می‌شود |
| سنجش واقعی ابر | `GET /health` روی Worker: مستقیم **200** در ۳٫۲۴s، از پروکسی `socks5h://127.0.0.1:10808` **200** در ۰٫۵۶s |
| گزارش مالک | `_send_direct` قبلاً از پروکسی سیستم ویندوز رد می‌شد (`WinError 10061`)؛ حالا با `ProxyHandler({})` واقعاً مستقیم می‌رود. شکست تحویل خلاصهٔ روزانه دیگر بی‌صدا نیست و در لاگ ثبت می‌شود |
| نویز وب‌هوک | هشدار «could not set the webhook» برای هر ربات حداکثر یک بار در ساعت |
| پلن ۱۲ ماهه | چهار ردیف `basic-12m`/`plus-12m`/`pro-12m`/`unlimited-12m` (۳۶۵ روز) به `DEFAULT_PLANS` اضافه شد؛ مهاجرت **v35** آن‌ها را به دیتابیس موجود اضافه می‌کند (فقط کدهای غایب، قیمت‌های ویرایش‌شده دست‌نخورده). `SCHEMA_VERSION = 35` |
| قیمت پیش‌فرض ۱۲ ماهه | دو برابر ۶ ماهه: ۳۶٬۰۰۰٬۰۰۰ / ۴۰٬۰۰۰٬۰۰۰ / ۴۴٬۰۰۰٬۰۰۰ / ۵۴٬۰۰۰٬۰۰۰ تومان — **تأیید مالک (۲۰۲۶-۱۲-۱۶)** |
| بیلد | `PyInstaller --noconfirm --clean packaging/mpp.spec` → `BUILD_EXIT=0`؛ `dist/MPP/mpp.exe` ۱۹٬۷۱۵٬۷۹۰ بایت (۲۰۲۶-۱۲-۱۶ ۱۵:۵۰) |
| نصب | **انجام شد (با اجازهٔ مالک)** — بکاپ برنامه `logs/app-backup-20261216-1600` و بکاپ دیتابیس `data/backups/mpp-before-v35-20261216.db`؛ `sha256` نصب‌شده = بیلد `3705d04c…`؛ موتور با `mpp-autostart.ps1` بالا آمد: PID 21192، فقط یک `mpp.exe`؛ schema زنده **۳۵**، پلن‌ها ۱۶ (۱۲ ماهه اضافه شد)، ۳ مشتری و ۱۴۲ مقصد دست‌نخورده؛ ۱۵۰ ثانیهٔ اول لاگ: صفر `WARNING`/`ERROR`/`CloudClientError`؛ `/health` ابر: `engine_state=online`, `age=2s` |
| اسکن Secret | `scan_secrets.py --worktree` → clean، exit 0 |
| قیمت ۱۲ ماهه | مالک تأیید کرد: ۳۶٬۰۰۰٬۰۰۰ / ۴۰٬۰۰۰٬۰۰۰ / ۴۴٬۰۰۰٬۰۰۰ / ۵۴٬۰۰۰٬۰۰۰ تومان |
| **تأییدنشده** | دیدن دو دکمه و منوی ۵ ردیفی در تلگرام توسط مالک؛ رسیدن واقعی یک پیام گزارش/خلاصه به چت مالک؛ بازبینی چشمی پنل‌ها؛ تست پس از restart ویندوز |

---

## ۲۶. دور ۲۰۲۶-۱۲-۱۷ — رفع D1، نویز وب‌هوک، پلن ۱۲ ماهه و اثبات گزارش

| پرسش | پاسخ واقعی امروز |
|---|---|
| تست کامل | `pytest tests -q -rA` → **۱۱۲۷ passed، ۰ failed، ۰ skipped** (exit 0)؛ `ruff check .` → پاک (exit 0) |
| همگام‌سازی ابر | ریشهٔ `HTTP 500 / 1101`: سقف ۱۰۰ پارامتر D1؛ درج ۱۶ پلن ۱۱۲ پارامتر شد. `cloud/src/engine.js` چانک ۱۴ پلن/۱۰ مشتری؛ `cloud/test/shim.mjs` همان سقف را اجرا می‌کند؛ Worker نسخهٔ `138cd1e9…` (و پیش از آن `4669c8ee…`) مستقر شد. لاگ: `cloud sync ok: 6 bot(s), 0 pending job(s), settings pending: none` هر ~۵ دقیقه؛ هیچ `cloud sync failed` جدیدی از ۲۰۲۶-۱۲-۱۷ نیست. |
| گزارش روزانه | `_send_preferred` اول از پروکسی سالم می‌رود و مستقیم پشتیبان است. ۲۰۲۶-۱۲-۱۶ ۲۰:۲۱:۴۵ و تلاش خودکار ۲۰۲۶-۱۲-۱۷ ۱۲:۰۴:۱۹ → `daily digest sent to the owner`؛ `daily-digest.json` = `2026-12-17`. تلاش‌های ۱۰:۵۲–۱۱:۵۲ فقط چون تونل `127.0.0.1:10808` بسته بود شکست خوردند (K-116). |
| نویز وب‌هوک | `_apply_webhooks` فقط یک خط info برای هر ربات در هر اجرا/بازیابی می‌نویسد؛ هشدار شکست هر ربات حداکثر هر ساعت یک بار، با رفع باگ monotonic (بعد از بوت تازه اولین شکست واقعی ثبت می‌شود). تست: `test_webhook_failures_are_cooled_down_but_a_real_failure_stays_logged`. لاگ امروز: ۶ هشدار فقط در ۱۰:۵۲ وقتی تونل واقعاً بسته بود؛ بعد از باز شدن تونل هیچ هشدار/خطای وب‌هوکی نیست. |
| پلن ۱۲ ماهه | ۴ پلن `*-12m` (۳۶۵ روز، ۳۶/۴۰/۴۴/۵۴ میلیون تومان) در `DEFAULT_PLANS`، مهاجرت v35 و دیتابیس زنده (۱۶ پلن). برش ۱۲تایی در `mpp/sub_bots.py` و `cloud/src/light.js` برداشته شد تا دکمهٔ خرید ۱۲ ماهه دیده شود. تست‌ها: خرید و تمدید واقعی (۳۶۵ + ۳۶۵ روز)، دکمهٔ `sb:buy:basic-12m` و فهرست لبه با ۱۶ پلن. |
| ماتریس عضویت | `membership_checks` = **۶۶۲** (همه `missing`، ۷ ربات × ۱۵ گروه لینک‌دار)؛ ۱۰ گروه لینک‌دار به `needs_review` رفتند (وضعیت نامشخص)، ۵ گروه لینک‌دار (حذف/غیرقابل‌دسترس) و ۱۲۴ گروه بی‌لینک طبق تصمیم مالک در `waiting` ماندند (K-114). مجموع زنده: **۱۰ `needs_review` و ۱۲۹ `waiting`**. برای تأیید عضویت، مالک باید ربات‌ها را در ۱۰ گروه لینک‌دار عضو/ادمین کند. |
| بیلد نصب‌شده | `PyInstaller packaging/mpp.spec` → `BUILD_EXIT=0`؛ `dist/MPP/mpp.exe` (`sha256 617edfcf…`، ۱۲:۰۹) روی نصب کپی شد؛ بکاپ `logs/app-backup-20261217-1210`؛ یک پروسهٔ `mpp.exe` (PID 2716)، schema 35. |
| اسکن Secret | `scripts/security/scan_secrets.py --worktree` → clean (exit 0). |
| **تأییدنشده** | دیدن پیام خلاصه در چت تلگرام با چشم مالک (لاگ موفق است)؛ عضو کردن ربات‌ها در ۱۵ گروه لینک‌دار؛ تست restart ویندوز.

## ۲۷. دور ۲۰۲۶-۱۲-۱۷ (۲) — /help واقعی، فالبک راهنما و منوی دستورها

| پرسش | پاسخ واقعی امروز |
|---|---|
| /help | ابر (`helpView` در `cloud/src/light.js`) و موتور (`USER_HELP_TEXT`/`_help` در `mpp/admin/bot.py`) حالا راهنمای گام‌به‌گام و فهرست دستورها را نشان می‌دهند؛ پیش از این ابر فقط «💬 پشتیبانی رسمی» می‌فرستاد. |
| فالبک متن آزاد | `_fallback_help`: سلام/Hello → خوش‌آمد + راهنما؛ متن نامربوط (عدد، متن طولانی) → «متوجه نشدم» + کارها و دستورها؛ سپس منوی کنترپنل. دیگر تنها تیتر پنل برگردانده نمی‌شود. |
| منوی ربات (Bot Menu) | بررسی زندهٔ `getMyCommands`/`getChatMenuButton` روی `@alinaziribot`: پیش‌فرض `start, help, menu`؛ چت `248157325` ۲۵ دستور؛ `5836011436` به‌خاطر عضویت هم‌زمان در مدیران ربات فقط ۱۷ دستور فقط‌خواندنی داشت که با اصلاح `register_commands` در بیلد بعدی ۲۵ می‌شود؛ دکمهٔ منو `type=commands` و اسکرین‌شات تست هم باز شدن منو را نشان می‌دهد. تنظیم BotFather لازم نیست (API بر BotFather اولویت دارد). |
| تست | `pytest tests -q -rA` → **۱۱۳۳ passed، ۰ failed** (exit 0)؛ `ruff check .` پاک؛ `cd cloud && node --test test/*.test.mjs` → **۴۷ passed، ۰ failed**. |
| **اعمال روی زنده** | Worker باید دوباره مستقر شود (`wrangler deploy`) و موتور با بیلد تازه بالا بیاید؛ تا آن زمان `@alinaziribot` همان رفتار قبلی را نشان می‌دهد. |
