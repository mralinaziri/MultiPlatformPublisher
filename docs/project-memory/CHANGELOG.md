# CHANGELOG — تاریخ تغییرات

قالب: [Keep a Changelog](https://keepachangelog.com/fa/1.1.0/) · نسخه‌گذاری: SemVer.
هر ورودی باید بگوید **چرا**، نه فقط **چه**. مقدار Secret هرگز اینجا نمی‌آید.

---

## [Unreleased] — ۲۰۲۶-۱۲-۲۰

### Added — حالت امن کار سنگین (`MPP_HEAVY_WORK=safe`) و هماهنگی سرور/کامپیوتر helper

- **چرا:** مالک خواست سرور ۵۱۲MB تا جایی که واقعاً امن است خودش کارهای سنگین را انجام دهد و کامپیوتر ویندوزی هنگام روشن بودن به‌عنوان کمک به سرور ملحق شود، بدون ارسال دوباره یا تداخل دو موتور روی یک ربات.
- **حالت امن (پیش‌فرض جدید `start-panel.sh`):** `MPP_HEAVY_WORK=safe`. سرور خودش دانلود/استوری/تک‌های گروه/همگام‌سازی ابر/بکاپ خودکار را انجام می‌دهد ولی با یک `HeavyWorkGate` مشترک (پیش‌فرض ۱ کار سنگین هم‌زمان؛ `MPP_HEAVY_MAX_CONCURRENT` ۱..۴) و سقف‌های قابل تنظیم و clamp‌شده: `MPP_HEAVY_MAX_DOWNLOAD_MB` (پیش‌فرض ۱۰، حداکثر ۵۰)، `MPP_HEAVY_DOWNLOAD_TIMEOUT_SECONDS` (۴۵)، `MPP_HEAVY_MAX_STORY_MB` (۸)، `MPP_HEAVY_MAX_STORY_PIXELS` (۱۶٬۰۰۰٬۰۰۰)، `MPP_HEAVY_STORY_TIMEOUT_SECONDS` (۳۰). `MPP_HEAVY_WORK=0` همان حالت خاموش قبلی است و `=1` سقف‌ها را برمی‌دارد؛ پیش‌فرض ویندوز/تست `full` ماند.
- **رفتار فراتر از سقف:** دانلود بزرگ‌تر از سقف، بزرگ‌تر از زمان یا وقتی اسلات پر است → `HeavyWorkDeferred` (زیرکلاس `DownloadError`)، پیام فارسی روشن به مالک و ثبت در جدول تازهٔ `heavy_download_tasks` (مدل `HeavyDownloadTask`) برای کامپیوتر؛ استوری بزرگ‌تر از حجم/پیکسل → `needs_manager_review` با کد `HEAVY_WORK_LIMIT`؛ اسلات پر برای استوری → برگشت به صف با ۳۰ ثانیه تأخیر؛ استوری طولانی‌تر از زمان → `HEAVY_WORK_LIMIT`. هیچ فایلی از دانلود ردشده روی دیسک نمی‌ماند.
- **هماهنگی helper:** `mpp/coordination.py` (جدول کار، claim اتمی با `UPDATE ... RETURNING` و lease ۱۸۰ ثانیه‌ای، گزارش نتیجه، `Coordinator`). سرور در `dashboard.py` دو endpoint `POST /api/helper/claim` و `POST /api/helper/result` پشت احراز هویت `X-MPP-Token` دارد. `/health` بلوک `coordination` (نقش `primary`/`helper`، `accepts_helpers`، `heavy_mode`، شمارش `helper_tasks`) بدون هیچ رازی نشان می‌دهد. کامپیوتر با `MPP_PRIMARY_URL` و `MPP_HELPER_TOKEN` در `.env` در حالت helper اجرا می‌شود: `_publish_allowed=False`، فوروارد محلی و polling ربات‌ها/پنل‌ها/زیرربات‌ها، حلقهٔ نگهداری و `HybridEngine` شروع نمی‌شوند؛ فقط `Coordinator` کارهای دانلود را با سقف کامل ویندوز انجام داده، فایل را با ربات مدیر به همان چت می‌فرستد، فایل موقت را پاک می‌کند و نتیجه را گزارش می‌دهد.
- **مستندات/حافظه:** `docs/DEPLOY_LINUX_FA.md` (بخش «حالت امن» + جدول سقف‌ها + راهنمای helper و هشدار ارسال دوباره)، `ADR-015` و به‌روزرسانی `ADR-014`، `K-121`/`K-122`، `T-130`/`T-131`، `.env.example` و `deploy/linux/mpp.env.example` (فقط نام متغیرها).
- **تست‌های تازه:** `tests/test_heavy_work_and_helper.py` (۱۵ تست: config/clamp، سقف حجم/زمان/اسلات دانلود، سقف حجم/پیکسل استوری و مسیر review/pending، claim یکتای کار helper، برگشت lease، واگذاری دانلود از `AdminBot`، توقف فوروارد در حالت helper، اجرای کامل `_step` دانلود/ارسال/گزارش، بلوک `/health`) و به‌روزرسانی تست اسکریپت پنل در `tests/test_hosted_optimizations.py` برای `safe`. تست هدفمند `tests/test_heavy_work_and_helper.py tests/test_hosted_optimizations.py tests/test_hosted_server.py tests/test_delivery.py tests/test_downloader.py` → **۷۰ passed** (exit 0).
- **بوت بستهٔ تازه از داخل `mpp-panel-bundle.tar.gz` روی DB خالی (ویندوز، `MPP_HEAVY_WORK=safe`، پورت ۸۸۹۶):** `/health` → **200** با `"coordination": {"role": "primary", "heavy_mode": "safe", ...}` و لاگ `heavy work is in safe mode: at most 1 heavy job at a time; download max 10 MB / 45s; story max 8 MB / 16000000 pixels / 30s`. حجم بسته **4,190,608 بایت**، SHA-256 `897a08ea6ba24662031dd610713eb94115d21b0f8fe4ae13af25fffdc73ec7d7`.
- **نتیجهٔ تست نهایی:** `pytest tests -q` کامل → **۱٬۱۸۴ تست جمع‌آوری‌شده، exit 0** (لاگ واقعی: `C:/Users/ali/AppData/Local/Temp/mpp-full-pytest-grow.log`)؛ `ruff check .` → `All checks passed!` (exit 0)؛ `bash -n deploy/panel/start-panel.sh` → exit 0؛ `git diff --check` → exit 0؛ اسکن Secret درخت کاری → «clean (work tree)».
- **تست‌نشده:** اجرای واقعی روی Wispbyte، helper واقعی بین سرور و ویندوز، و helper با فایل بزرگ‌تر از ۱۰MB در تلگرام واقعی (T-130/T-131).

---

## [Unreleased] — ۲۰۲۶-۱۲-۱۹

### Added — حالت سبک سرور (`MPP_HEAVY_WORK`) و انتقال کارهای سنگین به کامپیوتر مالک

- **چرا:** مالک خواست سرور ۵۱۲MB فقط فوروارد سبک و پنل را همیشه روشن نگه دارد و کارهای سنگین وقتی کامپیوتر خودش روشن است انجام شوند.
- **کنترل:** `HeavyWorkConfig` در `mpp/config.py` با `MPP_HEAVY_WORK` (پیش‌فرض `True` برای ویندوز/تست؛ `start-panel.sh` پیش‌فرض `0` می‌گذارد). `mpp doctor` فیلد `heavy_work` را نشان می‌دهد و شروع موتور خط `heavy work is off (MPP_HEAVY_WORK=0)` را در لاگ می‌نویسد.
- **فهرست دقیق کارهای سنگین و کنترل در حالت `MPP_HEAVY_WORK=0`:**
  1. **دانلود مدیا و آپلود فایل دانلودشده** (`/dl`, `/mp3`, لینک مستقیم/سایت با yt-dlp/ffmpeg) — `MediaDownloader.fetch` با `DownloadError` و پیام فارسی روشن رد می‌شود؛ فایلی نوشته نمی‌شود. با `MPP_HEAVY_WORK=1` روشن.
  2. **پردازش تصویر و ساخت استوری ۹:۱۶** (Pillow/ffmpeg، کارت متنی، تغییر اندازه) — `DeliveryManager` استوری را به `needs_manager_review` با کد `HEAVY_WORK_DISABLED` می‌برد و `transform_media` پلتفرم‌ها `heavy-work-disabled` برمی‌گرداند. فوروارد معمولی عکس/ویدیو دست‌نخورده است.
  3. **همگام‌سازی خودکار گروه/عضویت** — `onboarding.verify_due`، `cooperation_health.tick`، `_cooperation_phase5_tick` و `run_auto_recheck` از حلقه‌های نگهداری رد می‌شوند؛ کارهای دستی پنل/CLI همچنان کار می‌کنند.
  4. **همگام‌سازی خودکار ابر** — `HybridEngine._schedule_sync` (آینه‌داده و ثبت webhook) اجرا نمی‌شود؛ heartbeat و دریافت/اجرای کارهای صف ابری روشن می‌مانند.
  5. **بکاپ خودکار** — `App.maybe_auto_backup` در شروع و حلقهٔ نگهداری `None` برمی‌گرداند؛ بکاپ دستی پنل/CLI و پاک‌سازی بکاپ قدیمی روشن می‌مانند.
- **همیشه روشن:** دریافت پست کانال، صف و فوروارد هسته (شامل پیوست رسانه‌ای)، پنل وب، `/health`، prune محدود، پاک‌سازی موقت/دانلود/bکاپ قدیمی.
- **هیچ قابلیتی حذف نشد:** همهٔ موارد بالا با یک متغیر `MPP_HEAVY_WORK=1` در Variables پنل برمی‌گردند. مستندات در `docs/DEPLOY_LINUX_FA.md` (بخش «حالت سبک»)، K-121 در `KNOWN_ISSUES.md` و ADR-014 در `ARCHITECTURE_DECISIONS.md` ثبت شد.
- **تست‌های تازه در `tests/test_hosted_optimizations.py`:** `test_heavy_work_defaults_on_and_env_can_disable_it`، `test_media_downloader_is_blocked_in_light_mode`، `test_story_image_processing_is_disabled_in_light_mode`، `test_hybrid_auto_sync_is_skipped_in_light_mode`، `test_auto_backup_is_skipped_in_light_mode` و به‌روزرسانی تست اسکریپت پنل برای `MPP_HEAVY_WORK=0` — همه پاس. تست هدفمند `tests/test_hosted_optimizations.py tests/test_downloader.py tests/test_platform_engines.py tests/test_hybrid_engine.py tests/test_cooperation_module.py` → ۸۰ تست پاس (exit 0). بوت از بستهٔ نهایی Desktop با `MPP_HEAVY_WORK=0` روی DB خالی → `/health` 200 و لاگ `heavy work is off (MPP_HEAVY_WORK=0)` دیده شد.
- **نتیجهٔ تست نهایی:** `pytest tests -q` کامل → **۱٬۱۶۹ تست، exit 0** (لاگ واقعی: `C:/Users/ali/AppData/Local/Temp/mpp-full-pytest-final.log`)؛ `ruff check .` → `All checks passed!` (exit 0)؛ `bash -n deploy/panel/start-panel.sh` → exit 0؛ `git diff --check` → exit 0؛ اسکن Secret روی worktree و staged پاک.

### Changed — بهینه‌سازی برای Wispbyte (۵۱۲MB رم / ۱GB دیسک / ۳۵٪ CPU)

- **چرا:** پلن رایگان مالک منابع محدودی دارد؛ پنل وب برای هر درخواست thread بی‌سقف می‌ساخت، استخر SQLite تا ۱۵ اتصال داشت، لاگ/بکاپ سقف عملی نداشتند و کد خروج OOM فقط «exited» لاگ می‌شد.
- **پنل وب:** `BoundedThreadingHTTPServer` با سقف worker (پیش‌فرض ۸، در `start-panel.sh` عدد ۶) و timeout ۱۵ ثانیه؛ درخواست اضافه `503` می‌گیرد. `MPP_WEB_MAX_WORKERS` در config اضافه شد.
- **SQLite:** برای فایل `pool_size=4, max_overflow=6, pool_timeout=30` (حداکثر ۱۰ اتصال؛ تست همزمانی ۶ درخواستی `test_concurrent_requests_never_share_a_group` هم پاس می‌شود)، `PRAGMA cache_size=-2048` و `temp_store=FILE`؛ حافظهٔ کش هر اتصال ۲MiB و حداکثر ۲۰MB.
- **لاگ/بکاپ/موقت:** `MPP_LOG_LEVEL`، `MPP_LOG_MAX_BYTES`، `MPP_LOG_BACKUP_COUNT`، `MPP_BACKUP_KEEP_DAILY`، `MPP_BACKUP_KEEP_WEEKLY` با clamp اضافه شدند. `configure_logging` با `delay=True` و `prune_rotated_logs` فایل‌های `mpp.log.N` اضافی را پاک می‌کند. `cleanup_runtime_files` در شروع `serve` فایل‌های موقت/دانلود قدیمی، `.tmp` قدیمی و بکاپ‌های اضافی را پاک می‌کند؛ `App._maintenance_loop` هم `downloader.prune` را صدا می‌زند.
- **`start-panel.sh`:** `MALLOC_ARENA_MAX=2`، `MALLOC_TRIM_THRESHOLD_`، محدودکردن `OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`، `PYTHONDONTWRITEBYTECODE=1`، `ulimit -c 0`، سقف‌های لاگ/بکاپ/worker، خواندن پورت از `SERVER_PORT` علاوه بر `PORT`، و پیام/ری‌استارت مشخص برای کد ۱۳۷ (OOM/SIGKILL). `MPP_DATA_DIR` حالا مسیر SQLite را هم جابه‌جا می‌کند مگر `MPP_DB_URL` صریح باشد.
- **بسته:** `make_server_bundle.py --profile panel` کد `mpp/studio` و `mpp/admin/desktop.py` را حذف می‌کند؛ `banner.png` از ۱٫۴۹MB به ۳۳۷KB فشرده شد. بستهٔ نهایی Desktop: **۴٬۱۶۸٬۹۰۷ بایت (۴٫۰MB)، ۲۳۵ فایل، استخراج ۱۴MB، SHA-256 `a7e15a9989178bdcaf3fa80f90756131a02e189d4ee035eaf71c52084c595c9c`**.
- **مستندات:** بخش ۰ `docs/DEPLOY_LINUX_FA.md` برای Wispbyte قدم‌به‌قدم شد (Files/Extract/escrow/Start Command/Variables/ADDRESS و پورت/سلامت/محدودیت‌ها) و خطر ارسال دوباره در K-118 و راهنما نوشته شد؛ ADR-013 اضافه شد.
- **تست‌های واقعی:** `tests/test_hosted_optimizations.py` (۹ تست جدید: env/clamp، prune لاگ، چرخش محدود، SQLite pool/cache، سقف worker و 503، cleanup، اسکریپت، حذف studio/desktop از بسته) → **۹ passed**؛ تست‌های هدفمند هاست/لینوکس → passed. کانتینر واقعی Docker (Debian/glibc + Python 3.12.16) با `--memory=512m --memory-swap=512m --cpus=0.35`: `/health` 200، `/` بدون کوکی 401، ورود 303، پنل/API 200، کل کانتینر بی‌کار **۱۰۰–۱۰۸MiB/۵۱۲MiB**، Python **۸۴MiB RSS / ۷ thread**، CPU بی‌کار **۰٫۱۶–۰٫۲۳٪**، `/app` **۹۵MB**؛ `kill -9` فرزند → لاگ `code 137, likely the memory limit` و ری‌استارت ۵ ثانیه → `/health` دوباره 200؛ `docker stop` → خروج تمیز. بوت از داخل بستهٔ Desktop روی DB خالی → `/health` 200. چرخهٔ mock در همان پروسه: ۸۲٫۷→۸۴٫۳MB و تحویل `published` با `remote_id`.
- **تست‌نشده:** Wispbyte واقعی، کانتینر با DB زنده/تلگرام واقعی، تست فوروارد از صف. موتور محلی و Task Scheduler دست‌نخورده ماندند. `pytest tests -q` کامل → ۱٬۱۶۹ تست، exit 0؛ `ruff check .` و `bash -n` پاس.

### Added — استقرار روی هاست پایتونی لینوکس با `mpp serve`

- **چرا:** پنل هاست مالک فقط Runtime (Python) و Database (MongoDB/MariaDB/PostgreSQL/Redis) و Name می‌پرسد و باید بدون SSH/systemd، ربات فوروارد و پنل مدیریت و `/health` همیشه بالا بمانند. مسیر قبلی فقط موتور را بالا می‌آورد، `/health` نداشت و `/` بدون ورود کوکی مدیریتی می‌داد.
- **سرور واحد:** `mpp/server.py` + فرمان `python -m mpp serve --confirm-live`: یک پروسه شامل موتور/worker، پنل وب/API و `/health`. `SingleInstance` و `init_defaults()` حفظ شدند. `/health` عمومی است و فقط `ok/status/version/database/engine/time` برمی‌گرداند؛ DB خراب یا heartbeat کهنه/stalled → 503. اگر حلقهٔ ابری خاموش باشد یک heartbeat محلی `engine-alive.json` را تازه نگه می‌دارد.
- **امنیت وب:** bind غیرلوکال بدون `MPP_WEB_TOKEN` (حداقل ۱۶ نویسه) خطا می‌دهد. `/login` توکن را با مقایسهٔ constant-time می‌پذیرد، کوکی `HttpOnly; SameSite=Strict` می‌دهد و بعد از ۱۰ تلاش ناموفق در ۵ دقیقه 429 برمی‌گرداند. `/api/*` و `/metrics` در حالت توکن‌دار محافظت می‌شوند؛ مسیر loopback بدون توکن برای سازگاری محلی حفظ شد. `Origin: null` برای فرم ورود مجاز است (توکن خودش راز است).
- **مسیر داده و DB:** `MPP_DATA_DIR` اضافه شد و بکاپ پیش‌فرض کنار همان داده می‌رود. DB همان SQLite است؛ `start-panel.sh` مسیر `MPP_DB_URL` را روی SQLite ثابت می‌کند و DB انتخابی پنل (پیشنهاد: PostgreSQL) استفاده نمی‌شود.
- **پنل/لینوکس:** `deploy/panel/start-panel.sh` اکنون supervisor با backoff و هندل SIGTERM/SIGINT دارد، راز را از env پنل یا `.env` می‌خواند، `--confirm-live` را با `mpp serve` اجرا می‌کند و ورودی غیرلوکال بدون توکن را رد می‌کند. `mpp.service` همان `serve` را با `Restart=always` اجرا می‌کند. `install.sh` بسته‌های پین‌شده را نصب می‌کند. `requirements.txt` ریشه و `deploy/panel/requirements.txt` یکسان و پین‌شده (۱۸ بستهٔ runtime) شدند. `.env.example` و `deploy/linux/mpp.env.example` متغیرهای تازه را بدون مقدار واقعی توضیح می‌دهند. `docs/DEPLOY_LINUX_FA.md` بخش ۰ برای پنل پایتونی اضافه شد. `start-panel.sh` فایل `mpp-key-escrow.json` را هم کنار پوشهٔ برنامه و هم داخل آن پیدا می‌کند. بستهٔ نهایی روی Desktop با SHA-256 `865eb1a7…` بازسازی شد؛ روی Desktop مالک `mpp-key-escrow.json` و `mpp-key-escrow-passphrase.txt` ساخته شد (اثر انگشت کلید `8ec2528214857245`، همهٔ ۷ توکن ربات دیتابیس زنده با آن رمزگشایی شدند).
- **تست‌ها (واقعی):** `pytest tests/test_hosted_server.py tests/test_linux_deploy.py tests/test_dashboard_ui_18_panels.py -q` → **۳۳ passed**؛ Docker لینوکسی با `python:3.12` standalone on Debian/glibc: build موفق، `start-panel.sh` واقعی اجرا شد، `/health` → 200، `/` بدون توکن 401، ورود 303، `/` و `/api/console` با کوکی 200، کشتن `-9` پروسهٔ فرزند → لاگ `restarting in 5s` و `/health` دوباره 200، `docker stop` → خروج تمیز؛ مرورگر واقعی Chrome (CDP): ورود، ۱۴ گروه منو، ۳۰ پنل، ۹ API خواندنی 200، بدون خطای کنسول جز 401 اولیهٔ صفحهٔ ورود؛ تلگرام واقعی: `@alinaziribot` ادمین کانال «اتـو آریـا» (`-1002201010057`)، `sendMessage` پیام ۱۱۲۹ موفق و `deleteMessage` موفق؛ کپی DB زنده: pending صفر، ۴۰٬۵۷۷ ردیف بدون تغییر؛ نصب venv تمیز از `requirements.txt` موفق. `ruff check .` پاس. نتیجهٔ کامل `pytest tests -q` → **exit 0** (۱۱۵۵ تست جمع‌آوری شد؛ خطای تست صفر). اجرای اول این مجموعه هنگام ری‌استارت Runner قطع شد و در ۱۳:۲۱ از نو اجرا شد.
- **تست‌نشده:** اجرای واقعی روی پنل هاست علی، فوروارد کامل از صف روی لینوکس، و `/health` روی موتور محلی قدیمی بدون ری‌استارت (K-115).

---

## [Unreleased] — ۲۰۲۶-۱۲-۱۷

### Added — بستهٔ سبک و اسکریپت استارت برای پنل هاست Pterodactyl

- **چرا:** سرور مالک یک پنل هاست رایگان/کوچک است (`78.154.103.30:13182`، نود `FREE-EU-RO-25`، پلن Node، ۵۱۲ MB رم، ۱ GB دیسک، بدون SSH/systemd). بسته و اسکریپت قبلی به SSH و systemd نیاز داشتند.
- **فایل‌های تازه:** `deploy/panel/start-panel.sh` (ساخت venv، نصب وابستگی‌های runtime، پایتون محلی با `uv` اگر تصویر پایتون ۳٫۱۱+ نداشت، اجبار حالت direct، واردکردن خودکار escrow، اجرای `python -m mpp run --confirm-live` در پیش‌زمینه)، `deploy/panel/requirements.txt` (فقط ۶ وابستگی runtime، بدون yt-dlp/PySide6)، پشتیبانی `MPP_ESCROW_PASSPHRASE` در `deploy/linux/import-key.py` برای کنسول بدون TTY.
- **بستهٔ سبک:** `scripts/linux/make_server_bundle.py --profile panel` فقط `mpp/`، `deploy/`، `config/`، `data/` را می‌گیرد (بدون تست، مستندات، assets، scripts، packaging، tools، `__pycache__`) و `settings.toml` را از قبل direct می‌کند؛ خروجی واقعی از نصب زنده: **۵٫۱ MB**، ۱۹۳ فایل سورس. `tools/` و پوشه‌های مخفی هم از بستهٔ کامل حذف شدند.
- **برآورد منابع:** venv حداقلی ≈ ۷۰ MB؛ سورس+دیتابیس ≈ ۲۰ MB؛ با پایتون محلی `uv` ≈ ۱۰۰–۱۵۰ MB؛ مجموع ۱۰۰–۳۰۰ MB از ۱ GB. رم موتور ≈ ۶۰–۱۲۰ MB (ویندوز ۴۶ MB) در ۵۱۲ MB جا می‌شود. CPU 35% کافی است.
- **تعارض ویندوز:** در `docs/DEPLOY_LINUX_FA.md` بخش ۸ صریح شد که قبل از اولین Start روی پنل باید موتور ویندوز و وظیفه‌های Task Scheduler (`MultiPlatformPublisher-*`/`MPP-*`) خاموش/غیرفعال شوند؛ قفل `data/mpp.lock` فقط درون یک پوشه کار می‌کند و دو ماشین را هماهنگ نمی‌کند.
- **تست‌ها:** `bash -n deploy/panel/start-panel.sh` پاس؛ `pytest tests/test_linux_deploy.py -q` → **۷ passed** (تست تازهٔ پروفایل پنل)؛ `ruff check .` پاس؛ ساخت واقعی بستهٔ پنل از نصب زنده → ۵٫۱ MB، بدون docs/assets/scripts/tests/tools/master.key/backups و با `settings.toml` در حالت direct. اجرای `start-panel.sh` روی سرور واقعی انجام نشده (پنل هنوز در دسترس نیست).

### Added — بستهٔ استقرار لینوکس و انتقال MPP به سرور

- **چرا:** مالک یک سرور برای همیشه‌آنلاین‌بودن ربات‌ها خریده و می‌خواهد MPP از ویندوز به آن منتقل شود؛ در مخزن هیچ فایل استقرار لینوکسی (Docker/systemd/اسکریپت) وجود نداشت و تنها مسیر موجود ویندوز بود.
- **فایل‌های تازه:** `deploy/linux/install.sh` (نصب پایتون/وابستگی‌ها، کاربر و سرویس systemd، تایمر بکاپ)، `mpp.service`، `mpp-backup.service`/`.timer` + `backup.sh` (بکاپ روزانهٔ SQLite آنلاین + `.env` + `config` در `/var/backups/mpp`)، `import-key.py` (escrow ویندوز → `MPP_MASTER_KEY` در `.env`)، `prepare_settings.py` (حالت direct یا proxy)، `check-network.sh`، `mpp.env.example`، `scripts/linux/make_server_bundle.py` (ساخت `mpp-server-bundle.tar.gz` از سورس + دیتابیس سازگار + تنظیمات زنده)، راهنمای `docs/DEPLOY_LINUX_FA.md`.
- **کلید DPAPI:** `data/keys/master.key` ویندوزی روی لینوکس باز نمی‌شود؛ مسیر انتقال: `mpp key-export` روی ویندوز، سپس `import-key.py` روی سرور که کلید را به‌صورت `MPP_MASTER_KEY` در `.env` (۰۶۰۰) می‌گذارد. فایل escrow در بسته نیست.
- **پروکسی:** حالت پیش‌فرض direct است (سرور خارج از ایران مستقیم به `api.telegram.org` و Worker وصل می‌شود؛ پروکسی ویندوز 10808 نباید تنظیم شود چون fail-closed است). برای سرور فیلترشده حالت `--mode proxy --proxy-url socks5h://127.0.0.1:10808` و تونل محلی روی سرور پشتیبانی شده است. `check-network.sh` این تصمیم را می‌گیرد.
- **پورت‌ها:** فقط SSH ورودی لازم است؛ داشبورد 8765 فقط روی loopback و از طریق تونل SSH.
- **تست‌ها:** `bash -n` روی سه اسکریپت پاس؛ `pytest tests/test_linux_deploy.py -q` → **۶ passed**؛ `ruff check .` → پاس؛ `prepare_settings.py` روی کپی `settings.toml` زنده در هر دو حالت direct/proxy خروجی معتبر TOML داد؛ `make_server_bundle.py` روی نصب زنده → بستهٔ ۸٫۹MB با `app/data/mpp.db`، `app/config/settings.toml`، `app/.env`، `engine-id.txt` و بدون `master.key`/`backups`/`logs`/`tests`/`cloud`.
- **اجرا روی سرور واقعی:** انجام نشده؛ سرور هنوز در دسترس نیست (نیازمند سیستم‌عامل، IP و روش SSH از مالک).

### Fixed — راهنمای /help، فالبک پیام‌های نامربوط و منوی دستورها

- **چرا:** تست دستی ربات `@alinaziribot` نشان داد `/help` فقط دکمهٔ «پشتیبانی رسمی» می‌دهد و هیچ راهنما یا فهرست دستورها ندارد، و پیام‌های نامربوط (سلام، «Hello 123 😊»، «12345»، متن طولانی) فقط تیتر «🪟 کنترل‌پنل مدیریت کل» را برمی‌گردانند. هم‌چنین برای مالکی که در فهرست مدیران هر ربات هم هست، دستورهای scoped مالک با فهرست فقط‌خواندنی بازنویسی می‌شد.
- **ابر:** `cloud/src/light.js` تابع `helpView` با راهنمای گام‌به‌گام و فهرست دستورها (پیش‌فرض `start/plans/status/help` یا `config.commands` هر زیرربات) و دکمه‌های منو؛ پاسخ `/help` دیگر فقط «پشتیبانی رسمی» نیست. تست‌های Node در `cloud/test/worker.test.mjs` برای ربات مدیر و زیرربات.
- **موتور:** `mpp/admin/bot.py` متن راهنمای کاربر (`USER_HELP_TEXT`) و `/help` جداگانه برای مالک (فهرست کامل دستورها + دکمهٔ پنل) و کاربر عادی؛ فالبک متن آزاد (`_fallback_help`) برای سلام پاسخ خوش‌آمد + راهنما و برای بقیه «متوجه نشدم» + کارها و دستورها می‌دهد و بعد منوی مدیریت را می‌فرستد؛ `register_commands` شناسهٔ مالک را از فهرست فقط‌خواندنی مدیران ربات مستثنی می‌کند.
- **منوی ربات:** بررسی زندهٔ Bot API نشان داد `setMyCommands` و `setChatMenuButton` درست است (پیش‌فرض `start, help, menu`؛ چت مالک `248157325` هر ۲۵ دستور؛ دکمهٔ منو `type=commands`) و اسکرین‌شات `05-after-menu-click.png` هم منوی بازشده را نشان می‌دهد؛ نیازی به تنظیم BotFather نیست.
- **تست‌ها:** `pytest tests -q -rA` → **۱۱۳۳ passed، ۰ failed** (exit 0، شامل ۶ تست تازهٔ /help و فالبک)؛ `ruff check .` → پاک (exit 0)؛ `cd cloud && node --test test/*.test.mjs` → **۴۷ passed، ۰ failed**.
- **اعمال روی زنده:** برای اثر در `@alinaziribot` باید Worker دوباره مستقر (`cd cloud && npx --no-install wrangler deploy`) و موتور با بیلد تازه راه‌اندازی شود.

### Fixed — همگام‌سازی ابر (D1 1101)، نویز وب‌هوک و خرید پلن ۱۲ ماهه

- **چرا:** پس از افزودن ۴ پلن ۱۲ ماهه (مجموع ۱۶ پلن)، Worker در `/engine/sync` خطای `HTTP 500: error code: 1101` می‌داد چون D1 حداکثر ۱۰۰ پارامتر در هر کوئری می‌پذیرد و درج ۱۶ پلن ۱۱۲ پارامتر می‌ساخت؛ لاگ موتور هزاران تلاش ناموفق داشت. همچنین برش `[:12]` در فهرست تعرفه زیرربات‌ها و لبه، دکمه‌های خرید پلن‌های ۱۲ ماهه را پنهان می‌کرد.
- **ابر:** `cloud/src/engine.js` چانک پلن‌ها ۱۴ و مشتری‌ها ۱۰ (مشتق از سقف ۱۰۰)؛ `cloud/test/shim.mjs` همان سقف D1 را در شبیه‌ساز اعمال می‌کند؛ تست Node با ۱۶ پلن و ۱۲ مشتری؛ `cloud/src/light.js` فهرست تعرفه لبه بدون برش ۱۲تایی. استقرار `wrangler deploy` → نسخهٔ `138cd1e9-1d0b-4efc-9880-826ae9cb714b` (پیش از آن `4669c8ee…`)؛ تست Node → **۴۵ passed**.
- **موتور:** `mpp/hybrid/service.py` خط `cloud sync ok` برای هر همگام‌سازی موفق؛ هشدار `could not set the webhook` حداکثر هر ربات هر ساعت (و رفع باگ monotonic که بعد از بوت تازه اولین شکست واقعی را خفه می‌کرد)؛ خط info وب‌هوک فقط یک بار در هر اجرا/بازیابی؛ `mpp/ops/report.py` اولویت پروکسی سالم پیش از مسیر مستقیم؛ `mpp/sub_bots.py` حذف برش ۱۲تایی فهرست پلن‌ها.
- **پلن ۱۲ ماهه:** `DEFAULT_PLANS` و مهاجرت v35 هر دو چهار `*-12m` را دارند و دیتابیس زنده ۱۶ پلن دارد؛ تست‌های تازه خرید و تمدید واقعی (۳۶۵ روز + ۳۶۵ روز)، دکمهٔ `sb:buy:basic-12m` و فهرست لبه با ۱۶ پلن.
- **شاهد لاگ موتور:** `cloud sync ok: 6 bot(s), 0 pending job(s), settings pending: none` هر ~۵ دقیقه از ۲۰۲۶-۱۲-۱۷؛ هیچ `cloud sync failed`/`HTTP 500` جدید نیست. هشدار وب‌هوک فقط ۶ بار در ۱۰:۵۲ وقتی تونل واقعاً بسته بود؛ بعد از باز شدن تونل هیچ هشدار/خطای وب‌هوکی نیست. گزارش روزانه ۲۰۲۶-۱۲-۱۶ ۲۰:۲۱:۴۵ و تلاش خودکار ۲۰۲۶-۱۲-۱۷ ۱۲:۰۴:۱۹ (`daily digest sent to the owner`) بعد از باز شدن تونل موفق شدند.
- **ماتریس عضویت:** موتور زنده اسکن دوره‌ای را اجرا کرد؛ `membership_checks` = **۶۶۲** (همه `missing`)؛ ۱۰ گروه لینک‌دار به `needs_review` رفتند، ۵ گروه لینک‌دار (حذف/غیرقابل‌دسترس) و ۱۲۴ گروه بی‌لینک طبق تصمیم مالک در `waiting` ماندند (مجموع: ۱۰ `needs_review`، ۱۲۹ `waiting`).
- **بیلد/نصب:** `PyInstaller packaging/mpp.spec` → `BUILD_EXIT=0`؛ `dist/MPP/mpp.exe` با `sha256 617edfcf…` (۱۲:۰۹) نصب شد؛ بکاپ `logs/app-backup-20261217-1210`؛ موتور با یک پروسه (PID 2716) بالا آمد و schema 35 دست‌نخورده ماند.
- **تست‌ها:** `pytest tests -q -rA` → **۱۱۲۷ passed، ۰ failed، ۰ skipped** (exit 0؛ شامل ۳ تست تازهٔ این دور)؛ `ruff check .` → پاک (exit 0)؛ `scan_secrets --worktree` → clean (exit 0).
- **working tree:** طبق دستور، تغییرات این دور commit/push نشده‌اند.

## [Unreleased] — ۲۰۲۶-۱۲-۱۶

### Verified — بیلد تازهٔ HEAD، نصب و تست واقعی تلگرام

- **چرا:** بیلد نصب‌شده (۱۵:۵۰) دو commit بعدی (`52a751f` اعتبارسنجی `exam_url` و `5901085` جلوگیری از فوروارد به خود مبدأ) را نداشت و مالک اجازهٔ تست واقعی داد.
- **بیلد و نصب:** `PyInstaller packaging/mpp.spec` از HEAD → `BUILD_EXIT=0`؛ `dist/MPP/mpp.exe` (`sha256 98f52950…`، ۱۹:۱۱) روی نصب کپی شد؛ بکاپ `logs/app-backup-20261216-1912` و `logs/mpp-before-reinstall-20261216-1912.db`؛ موتور با یک پروسه (PID 1368) بالا آمد، heartbeat تازه، schema 35، ۵ ربات زیرمجموعه Supervisor شروع شدند.
- **تست واقعی گزارش:** `sendMessage` با ربات مدیر از طریق پروکسی `127.0.0.1:10808` → `ok: true`، `message_id: 607` در چت مالک (248157325). ارسال مستقیم بدون پروکسی از این ماشین شکست می‌خورد (timeout)؛ مسیر پروکسی سالم است.
- **منو/دستورها:** `getMe` → `@alinaziribot` (id 8851146277)؛ `getMyCommands` پیش‌فرض: `start`, `help`, `menu`؛ محدودهٔ چت مالک: ۲۵ دستور (شامل `hub`, `dl`, `mp3`, `panel`, `status`, `pause`, `resume`, …)؛ ۵ ربات زیرمجموعه هر کدام `start`, `plans`, `help`, `status`, `panel` دارند. منوی ۵ ردیفی هاب و دکمهٔ «این گروه ربات را قبول نمی‌کند» در سورس همین بیلد هستند؛ دیدنشان با زدن `/start` در تلگرام تأیید مالک را می‌خواهد.
- **مقاصد:** طبق توضیح مالک، ۱۲۴ گروه بی‌لینک موقتاً اسکن نمی‌شوند و بعد از اضافه‌شدن لینک اسکن می‌شوند؛ ردیف‌های `helper_pool` (۱۳۹) نگه داشته می‌شوند؛ کد اسکن تغییر نکرد. ثبت در `KNOWN_ISSUES.md` (K-114) و `PENDING_TASKS.md`.
- **دیده‌شده حین تست:** همگام‌سازی ابر `HTTP 500: error code: 1101` برمی‌گرداند (K-115)؛ ارسال مستقیم بدون پروکسی timeout می‌دهد.

### Fixed — دو نمایش درست در MPP Studio و ثبت نتیجهٔ اسکن پلن ۵

- **چرا:** در بازبینی چشمی Studio کارت «متریک‌ها» خالی بود (پیلود جمع‌های SQL را اعشاری می‌فرستد و
  صفحه فقط `int` را می‌پذیرفت) و «اطلاعات نصب» همه «—» و «نسخه: MOCK» نشان می‌داد چون
  `App`/`Database` صفت `root`/`path` ندارند.
- **کد:** `mpp/studio/pages.py` پذیرش `int|float` در متریک‌ها، نسخه از `mpp.__version__`،
  مسیر نصب از `config.root`، مسیر دیتابیس از `db.url`، schema از پنل یا `SCHEMA_VERSION`،
  و برچسب فارسی برای `delivery_attempts`/`delivery_published`.
- **تست:** تست تازه در `tests/test_studio_ui.py`؛ `pytest tests/test_studio_ui.py -q -rA`
  → **۳۱ passed، exit 0**؛ `ruff check mpp/studio/pages.py tests/test_studio_ui.py` پاک.
- **اسکن پلن ۵:** `scripts/cooperation/scan_phase5.py` روی کپی، ۱۵ گروه قابل‌اسکن از ۱۳۹ گروه
  (۱۲۴ گروه لینک دعوت ندارند)، ۷ ربات، ۱۰۵ بررسی، همه `missing`، بدون FloodWait/خطا؛
  ۱۰۵ ردیف `phase5-live` و audit در دیتابیس زنده ثبت شد؛ `integrity_check=ok`.

### Fixed — جلوگیری از فوروارد شدن پست کانال مبدأ به خودش

- **چرا:** مالک کانال مبدأ را به‌عنوان مقصد هم ثبت کرد تا ارسال از ربات تأیید شود؛ اگر همان
  کانال در چرخهٔ مقصدهای فعال بماند، هر پست آن دوباره به خودش فوروارد می‌شود و حلقه می‌سازد.
- **کد:** `mpp/core/routing_engine.py` در مسیر قدیمی (بدون Route) مقصدی را که پلتفرم و
  `external_id` آن با خود مبدأ یکی است کنار می‌گذارد.
- **تست:** `tests/test_content_routing.py::test_a_source_channel_is_never_routed_back_to_itself`؛
  `pytest tests/test_content_routing.py tests/test_routing_limit.py tests/test_publish_routes.py -q`
  → **۲۲ passed**؛ `ruff check .` سبز.

### Fixed — پایداری همگام‌سازی ابر، گزارش مالک و نویز لاگ

- **چرا:** لاگ موتور ۲۱۵۰ خطای `CloudClientError: /engine/sync unreachable` داشت چون پس از هر شکست
  زمان تلاش به‌روز نمی‌شد و حلقهٔ ۳ ثانیه‌ای بی‌وقفه دوباره تلاش می‌کرد. گزارش مالک هم
  «مستقیم» از پروکسی سیستم ویندوز رد می‌شد و با `WinError 10061` شکست می‌خورد.
- **کد:** `mpp/hybrid/client.py` مسیر جایگزین از پروکسی تنظیم‌شدهٔ تلگرام وقتی مسیر مستقیم
  شکست بخورد؛ `mpp/hybrid/service.py` شمارندهٔ `sync_failures`، `last_sync_attempt_at`،
  هشدار حداکثر هر ۱۰ دقیقه، و هشدار وب‌هوک هر ربات حداکثر هر ساعت؛ `mpp/hybrid/engine.py`
  `_sync_due()` با backoff؛ `mpp/ops/report.py` ارسال مستقیم با `ProxyHandler({})` و ثبت
  خطای تحویل خلاصهٔ روزانه.
- **تست:** `pytest` هدفمند (۶ فایل) exit 0؛ `pytest tests` → **۱۱۱۹ passed، exit 0**؛
  `ruff check .` exit 0؛ سنجش واقعی `GET /health`: مستقیم ۲۰۰ (۳٫۲۴s)، پروکسی ۲۰۰ (۰٫۵۶s).

### Added — پلن‌های ۱۲ ماهه (نیازمندی ۵)

- **چرا:** کاتالوگ فقط ۱/۳/۶ ماه داشت؛ نیازمندی مالک ۱۲ ماه هم می‌خواهد.
- **کد:** `mpp/customers/plans.py` چهار ردیف ۳۶۵ روزه (`basic-12m`، `plus-12m`، `pro-12m`،
  `unlimited-12m`) با قیمت پیش‌فرض دو برابر ۶ ماهه (قابل ویرایش در پنل)؛ مهاجرت **v35**
  `_twelve_month_plans` در `mpp/database/migrations.py` فقط کدهای غایب را به دیتابیس موجود
  اضافه می‌کند؛ `SCHEMA_VERSION = 35`.
- **تست:** `tests/test_plans_and_daily_quota.py` دو تست تازه (کاتالوگ و مهاجرت idempotent)؛
  `tests/test_membership_engine_migration.py` به ۳۵ به‌روز شد.
- **بیلد و نصب:** `dist/MPP/mpp.exe` تازه (۲۰۲۶-۱۲-۱۶ ۱۵:۵۰، `BUILD_EXIT=0`)؛ با اجازهٔ مالک نصب شد
  (بکاپ `logs/app-backup-20261216-1600` و دیتابیس `data/backups/mpp-before-v35-20261216.db`)؛
  موتور با PID 21192 بالا آمد، schema زنده ۳۵ شد، ۱۶ پلن و ۳ مشتری حفظ شدند.

## [Unreleased] — ۲۰۲۶-۱۲-۱۰

### Added — دکمهٔ «این گروه ربات را قبول نمی‌کند» و دکمهٔ «افزودن ربات‌ها» در منوی اصلی

- **چرا:** بعضی گروه‌ها ربات را نمی‌پذیرند؛ اگر همان گروه در صف بماند، هر همکار بعدی
  وقتش را برای آن تلف می‌کند. همکار باید بتواند گروه را یک‌بار برای همیشه رد کند و
  بی‌وقفه گروه بعدی را بگیرد. دکمهٔ همکاری هم از کارت فوروارد برداشته شد و
  «افزودن ربات‌ها» در منوی اصلی، زیر «امتحان یار» نشست.
- **کد:** `mpp/cooperation/service.py` متد `reject_group()` (وظیفه لغو، گروه
  `enabled=False` و `status='disabled'` برای همه، شمارندهٔ `rejected_tasks`، سپس
  تخصیص گروه بعدی)؛ `mpp/cooperation/texts.py` برچسب `REJECT_LABEL`، دکمهٔ
  `co:reject:<id>` در صفحهٔ وظیفه و نتیجه، و `rejected_view()`؛ هندلر `co:reject:` در
  `mpp/admin/bot.py` و `mpp/sub_bots.py`؛ `mpp/hub/ui.py` ردیف `MAIN_ADD_BOTS`
  («🤖 افزودن ربات‌ها به گروه» → `co:menu`) زیر ردیف «امتحان یار» و حذف دکمهٔ
  «همکاری با ما» از کارت فوروارد.
- **تست:** `ruff` سبز؛ `pytest tests/test_cooperation_module.py tests/test_cooperation_pool.py
  tests/test_admin_bot.py tests/test_sub_bot_helpers.py tests/test_hub.py
  tests/test_hub_brand.py -q` → **۱۰۷ passed**.

### Added — جریان «همکاری» با لینک عمومی گروه، دو ربات واقعی و دکمهٔ «تمام شد»

- **چرا:** فقط صاحب/ادمین گروه می‌تواند ربات را اضافه کند؛ Bot API متد join ندارد.
  پس ربات باید آدم‌ها را یکی‌یکی راهنمایی کند و خودش عضویت را تأیید کند. آیدی عددی
  گروه برای دعوت کار نمی‌کند؛ لینک عمومی `t.me/<username>` لازم است.
- **کد:** `mpp/cooperation/texts.py` نام نمایشی و `@username` را از getMe نشان می‌دهد،
  فقط یک لینک در هر پیام، دکمه‌های «ربات‌ها را اضافه کردم، چک کن» و «تمام شد»، و
  `finished_view`؛ `mpp/cooperation/service.py` متدهای `refresh_bot_identity()`،
  `finish_flow()`، `active_bot_profiles()` و تنظیم `coop.campaign_group_ids` (خالی =
  همهٔ گروه‌ها)؛ `mpp/cooperation/verifier.py` متد `get_me()`؛ هندلر `co:finish` در
  `mpp/admin/bot.py` و `mpp/sub_bots.py`. وضعیت هر همکار در جدول‌های `coop_*` می‌ماند،
  پس ری‌استارت ربات جریان را از همان گروه ادامه می‌دهد.
- **دادهٔ محلی (نه در مخزن):** لینک عمومی ۱۵ گروه در `coop_groups.invite_link` و
  `destinations.invite_link`؛ فقط دو ربات `alinaziribot` و `Aria_AutogaleryBot` در
  جریان فعال‌اند؛ `campaign_group_ids` روی همان ۱۵ گروه تنظیم شد.
- **تست:** `ruff check mpp/cooperation mpp/admin/bot.py mpp/sub_bots.py` سبز؛
  `pytest tests/test_cooperation_module.py tests/test_cooperation_pool.py
  tests/test_admin_bot.py tests/test_sub_bot_helpers.py -q` → **۵۶ passed**؛ اجرای
  واقعی جریان روی کپی دیتابیس با Bot API واقعی: `getMe` هر دو ربات، پیام وظیفه،
  بررسی `getChatMember` (هر دو `missing` → همان لینک + دلیل)، بستن با `finish_flow`.
  بیلد/ری‌استارت انجام نشد؛ موتور در حال اجرا کد قبلی را دارد.

## [Unreleased] — ۲۰۲۶-۱۲-۱۴ (فاز ۶ تا ۸)

### Added — فاز ۸: ممیانی نهایی، اسکریپت snapshot و جدول ۱۷ بند

- **چرا:** فاز ۸ نیمه‌کاره بود و ادعاهای پیش‌نویسش با مخزن نمی‌خواند (برنچ اشتباه،
  اسکریپت ناموجود، schema ۳۴ روی کپی مخزن درست نبود). بدون شاهد اجرایی، هیچ بندی
  نباید PASS اعلام شود.
- **چه:** `scripts/phase8/delivery_snapshot.py` (فقط‌خواندنی، `mode=ro`) و گزارش
  `docs/reports/mpp-phase8-2026-12-13.md` با ۱۷ بند: **۱۲ PASS، ۰ FAIL، ۵ BLOCKED**.
  تعریف جداسازی اصلاح شد: هم‌پوشانی `coop_groups` با ردیف‌های `helper_pool` عمدی است؛
  تخلف یعنی گروه همکاری `customer_id` بگیرد.
- **تست واقعی:** `pytest tests` روی برنچ فاز ۸ → **۱۰۶۳ passed، ۱ skipped، ۸۰۷٫۲۸s،
  exit 0**؛ ۱۴۳ تست هدفمند همکاری/عضویت → exit 0؛ `ruff check .` → exit 0؛
  `compileall` → exit 0؛ `scan_secrets --worktree` و `--staged` → clean، exit 0.
- **اجرا نشد:** اسکن واقعی Bot API، دیدن پنل، فوروارد واقعی (T-106/T-108/T-109/T-114).

### Changed — مهاجرت ۳۱ → ۳۴ روی دیتابیس واقعی، با بکاپ و مقایسهٔ ردیف

- **چرا:** مرکز فرمان روی دیتابیس واقعی عدد نمی‌داد، چون جدول‌های فاز ۲ تا ۵
  ساخته نشده بودند. مالک اجازه داد، به شرط ترتیب: تست سبز → بکاپ → کپی و
  مقایسه → اعمال → شمارش دوباره.
- **ترتیب اجرا:** `pytest tests` بدون `--deselect` → ۱۰۶۳ passed، ۱ skipped،
  exit 0. `ruff check .` → exit 0. سپس بکاپ
  `data\backups\mpp-pre-migration-20261214-195012.db`؛ مهاجرت روی کپی با
  اختلاف فقط در `schema_migrations`؛ سپس روی `mpp.db` واقعی.
- **نتیجه:** ۶۶ → ۷۲ جدول، ۳۸٫۴۰۳ → ۳۸٫۴۰۶ ردیف، فقط `schema_migrations`
  عوض شد. هیچ جدول یا ردیفی کم نشد. `unexpected_row_diff: {}`.
- **رگرسیون فورواردر روی کپی دیتابیس واقعی:** یک تحویل از مسیر واقعی
  `DeliveryManager` با آداپتور جعلی: `forwarded: 1`، `sent: 0`،
  `status: published`. هیچ پیامی به تلگرام نرفت.
- **مرز فاز ۶ روی کپی واقعی:** ۱۳۹ گروه همکاری، ۱۵ در دامنه، ۱۴۲ مقصد،
  ۰ مقصد متعلق به مشتری، ۰ تخلف، `clean: true`.
- **سه تست قرمز قدیمی:** ۴۳ تست همان فایل‌ها سبز (exit 0)؛ ریشه‌ها: fixture
  `maintenance=SimpleNamespace(...)` (رفع در تست)، `openpyxl` (نصب `[excel]`)،
  و وابستگی ترتیب (در اجرای کامل سبز).
- **اعمال‌نشده:** هیچ تماس واقعی با تلگرام؛ دیدن پنل در مرورگر؛ روشن‌کردن
  `auto_reassign` و اسکن دوره‌ای.

## [Unreleased] — ۲۰۲۶-۱۲-۱۴

### Added — فاز ۴ و ۵ روی یک برنچ: صداقت schema، رهگیری اکشن، دستهٔ کوچک اسکن

- **چرا:** سه حلقه باز مانده بود. مرکز فرمان روی دیتابیس schema 31 عدد صفر
  نشان می‌داد که شبیه «همه‌چیز درست است» بود؛ اکشن‌های پنل در جدول audit رد
  نمی‌گذاشتند؛ و یک پاس اسکن سلامت کل دامنه را می‌پیمود، پس ساعت‌ها طول می‌کشید.
- **گیت schema:** `MembershipCommandCenter.schema_state()` نسخه و جدول‌های نو را
  می‌خواند؛ اگر جدولی نباشد `payload()` پاسخ `available: false` و پیام «دادهٔ این
  بخش موجود نیست (schema 31)» می‌دهد. UI همین را در `#mccNotice` نشان می‌دهد.
- **رهگیری:** `membership_action` هر اکشن پنل را — انجام‌شده یا ردشده — با
  `dashboard:<name>` در `membership_audit_logs` ثبت می‌کند.
- **گروه تازه:** اکشن `group-add` و فرم «گروه تازه» در صفحهٔ گروه‌ها؛ تجزیه از
  `import_cooperation_groups`، تکراری رد، بدون تماس تلگرام.
- **وزن‌های اولویت در Configuration Center:** هفت `w_*` با نوع `float`؛ منفی
  مجاز (`w_reports`)، مقدار نامتعارف رد.
- **دستهٔ اسکن:** `health_batch_groups` (پیش‌فرض ۱۰) و ترتیب قدیمی‌ترین بررسی؛
  `HealthChecker.run` پارامتر `limit` هم گرفت.
- **تست واقعی:** `pytest tests` بدون `--deselect` → **۱۰۶۳ passed، ۱ skipped،
  ۲۰۶.۰۶ ثانیه، exit 0**. `ruff check .` → All checks passed. 
  `scan_secrets.py --worktree` → clean. تست‌های تازه: گیت schema 31، audit اکشن،
  وزن‌های اولویت، دستهٔ سلامت، مسیر گروه تازه.
- **اعمال‌نشده:** مهاجرت ۳۲–۳۴ روی دیتابیس واقعی اجرا نشد (T-111) و هیچ تماس
  واقعی با تلگرام انجام نشد.

## [Unreleased] — ۲۰۲۶-۱۲-۱۳

### Added — فاز ۳ تکمیل شد: منبع زندهٔ عضویت و مسیر اصلاح شناسه گروه

- **چرا:** دو حلقه باز مانده بود. فاز ۲ فقط اسکن دوره‌ای را داشت، چون
  `ALLOWED_UPDATES` در `getUpdates` شامل `my_chat_member` نبود و آپدیت حتی
  به کد هم نمی‌رسید. و ۱۲۴ گروه از ۱۳۹ گروه شناسهٔ قابل‌بررسی نداشتند و هیچ
  مسیری برای درست کردنشان نبود (فقط فهرست).
- **منبع زندهٔ عضویت:** `ALLOWED_UPDATES` حالا `my_chat_member` را می‌گیرد و
  `apply_membership_update(app, payload)` در `mpp/collectors/telegram_updates.py`
  هر آپدیت را به `MembershipMatrix.apply_chat_member` می‌رساند. هر ربات با توکن
  خودش poll می‌شود، پس منبع همان ربات است. خطای ذخیره فقط لاگ می‌شود و polling
  متوقف نمی‌شود.
- **مسیر اصلاح شناسه:** `CooperationService.fix_identifier` با
  `parse_group_identifier` (`@name` / لینک عمومی / آیدی عددی / لینک دعوت، و
  رد کردن `t.me/c/…` که عضویتش بررسی‌شدنی نیست)، `set_pending_fix` /
  `pending_fix` / `clear_pending_fix`؛ در ربات مدیر «🔧 گروه‌های نیازمند اصلاح»
  (`co:fix`) → `co:fixone:<id>` → پیام سادهٔ بعدی مدیر همان شناسه است
  (`router.handle_admin_text`). گروه بعد از اصلاح فوراً در اسکن بعدی می‌آید؛
  لینک دعوت تنهایی گروه را قابل‌مأموریت نمی‌کند و همین را به مدیر می‌گوید.
- **بستن K-093 (تست هنگام‌کننده):** ریشه با `faulthandler` پیدا شد، نه حدس:
  `AdminBot.handle_update` برای کاربر غیرمدیر `MembershipGate.check` را مستقیم
  در حلقهٔ asyncio صدا می‌زد و آن یک `urlopen` واقعی است؛ تست هم گیت شبکه‌ای
  جعلی نداشت. اکنون گیت با `asyncio.to_thread` اجرا می‌شود (حلقهٔ ربات دیگر
  بلاک نمی‌شود) و helper تست یک `MembershipGate` جعلی دارد (`_fake_gate`).
- **تست واقعی (بدون `--deselect`):** `python -m pytest tests -q` →
  **۱۰۰۷ passed، ۱ skipped، ۷۲۳.۶ ثانیه، exit 0**. `python -m ruff check .` →
  All checks passed. `scan_secrets.py --worktree` → clean. تست‌های تازه: ۹ تست
  در `tests/test_coop_bot_flow.py` (صف اصلاح، اصلاح با نام، لینک دعوت تنها،
  شناسهٔ غلط، لینک خصوصی، دو تست آپدیت زنده) و ۱ تست انتها-به-انتها در
  `tests/test_admin_bot.py` (پیام مدیر → گروه اصلاح‌شده).

## [Unreleased] — ۲۰۲۶-۱۲-۱۰

### Added — فاز ۶: مرز سخت با حساب مشتری و اتصال خواندنی به فورواردر (۲۰۲۶-۱۲-۱۲)

- **چرا:** هر ۱۳۹ گروه همکاری هم‌زمان در `destinations` با `helper_pool=1` بودند و
  مسیر انتخاب گروه مشتری هیچ چیزی را از گروه همکاری جدا نمی‌کرد. یعنی یک مشتری
  می‌توانست گروه همکاری را در سهمیهٔ خود بگیرد و اعتبارش را برای آن خرج کند.
- **مرز:** `mpp/cooperation/boundary.py` — `is_cooperation_destination` + گزارش
  `separation_report` (تعداد هر دو طرف و ردیف‌های متخلف، بدون چت‌آیدی).
- **گارد روی نوشتن:** `select_destinations` گروه همکاری را با `skipped_cooperation`
  رد می‌کند و `link_destination` خطای روشن می‌دهد؛ گروه محصول مثل قبل لینک می‌شود.
- **اتصال خواندنی:** `mpp/cooperation/integration.py` (`CustomerIntegration.snapshot`)
  با مشتری، اشتراک، سهمیه، پیوند همکار↔مشتری، ربات‌ها، خطاها و دو کلید توقف
  جداگانه؛ ویو تازهٔ `?view=integration` + کارت در پنل کنترل.
- **قفل جدول‌های قدیمی:** تست سورس + تست شمارش ثابت می‌کند `helpers`/`helper_tasks`
  نوشته نمی‌شوند.
- **ماندگاری:** تست بستن و بازکردن دوبارهٔ اپ: تعداد همهٔ جدول‌ها و تنظیم‌ها برابر است.
- **شاهد روی کپی دیتابیس واقعی:** ۱۳۹ گروه همکاری، ۱۵ در دامنه، ۱۳۹ در استخر،
  ۰ گروه مشتری، ۰ تخلف (`clean: true`)، ۳ مشتری، ۷ ربات همکاری، ۲ فعال.
- **تست:** `tests/test_cooperation_integration.py` → **۱۴ passed**؛ نتیجهٔ کامل در
  `docs/reports/mpp-phase6-2026-12-12.md`.

### Added — فاز ۵: هوش و خودکارسازی موتور عضویت (۲۰۲۶-۱۲-۱۲)

- **چرا:** فاز ۴ فقط نمایش بود؛ صف بدون مالک واحد می‌ماند، رباتِ حذف‌شده کشف
  نمی‌شد، وضعیت گروه با ماتریس ناهم‌خوان بود و مالک هیچ کلید توقفی نداشت. حالا
  هر پنج کار از دادهٔ ذخیره‌شده انجام می‌شود و هر کدام dry-run دارد.
- **دامنهٔ محدود مالک:** `mpp/cooperation/scope.py` — کلید `coop.domain_invite_only`
  (پیش‌فرض روشن) همهٔ شمارنده‌ها، ماتریس، صف، اسکن و دو پنل فاز ۴ را به گروه‌های
  دارای لینک دعوت محدود می‌کند؛ بقیه فقط شمرده می‌شوند (`groups_out_of_scope`).
- **Health Checker / Removal / Reconcile / Recovery:** `mpp/cooperation/watch.py` —
  ثبت هر پاسخ در `membership_checks` (ربات، چت، وضعیت، زمان، منبع، کد خام، تلاش)،
  احترام کامل به `retry_after` با سقف، ۹ دستهٔ خطا، توکن نامعتبر ⇒ بدون مأموریت.
- **صف هوشمند و تخصیص خودکار:** `mpp/cooperation/automation.py` — قفل با
  `UPDATE ... WHERE assigned_helper_id IS NULL`، انتخاب کم‌بارترین همکار با رعایت
  سقف، کلید `auto_reassign` (پیش‌فرض خاموش)، توقف فوری، dry-run، Configuration Center.
- **Reputation و ضدتقلب:** `mpp/cooperation/reputation.py` — امتیاز فقط از نتیجهٔ
  تأییدشده، ۵ سطح، رتبه، تاریخچه، پرچم ادعای باطل.
- **Audit Trail:** جدول تازهٔ `membership_audit_logs` + مهاجرت ۳۴ (`SCHEMA_VERSION=34`).
- **پنل ۳۰:** `mcc-control` («کنترل و هوش») با کلیدها، اقدام‌ها، رتبه و ممیزی.
- **اسکریپت اسکن واقعی:** `scripts/cooperation/scan_phase5.py` (کپی با Backup API).
- **تست:** `pytest tests -q` → ۱۰۵۸ تست جمع‌آوری، ۱۰۵۷ سبز، ۱ شکست زمان‌سنجی
  نامرتبط (`exit 1`؛ همان تست تنها سبز است)؛ `tests/test_membership_intelligence.py`
  → **۲۱ passed**؛ `ruff check .` → `All checks passed`؛ `compileall` → `exit 0`؛
  `scan_secrets --worktree` → clean. جزئیات: `docs/reports/mpp-phase5-2026-12-10.md`.
- **اسکن واقعی:** ۱۵ گروه × ۷ ربات = ۱۰۵ بررسی روی کپی دیتابیس؛ همه `unknown` با
  کد خام `URLError` چون پروکسی `127.0.0.1:10808` خاموش بود (K-098).

### Added — فاز ۴: مرکز فرماندهی عضویت در کنسول وب (۲۹ پنل، API واقعی)

- **چرا:** فاز ۲/۳ موتور و ربات را ساخت، ولی مالک نمی‌توانست از کنسول وب ببیند کدام
  گروه ناقص است، کدام ربات خطا دارد و کدام مأموریت رها شده. حالا همهٔ این‌ها روی دادهٔ
  واقعی دیتابیس دیده و اداره می‌شود؛ هیچ عدد یا دکمهٔ ساختگی اضافه نشد.
- **ماژول تازه:** `mpp/membership_center.py` — `MembershipCommandCenter` با هفت نما
  (`summary`, `bots`, `groups`, `matrix`, `tasks`, `analytics`, `errors`, `helper`) و
  اکشن‌های مالک. شمارندهٔ «عضویت موردنیاز» از «گروه فعال × ربات فعال» محاسبه می‌شود و
  «گروه مشکل‌دار» گروهی است که مجموعهٔ ربات‌های تأییدشده‌اش با ربات‌های فعال برابر نیست.
- **API:** `GET /api/membership?view=...` (با همان توکن کوکی/`X-MPP-Token`) و
  `POST /api/console/membership-*`. `sections["membership"]` به اسنپ‌شات `/api/console`
  هم اضافه شد تا KPI ها از اولین رندر درست باشند.
- **۷ پنل تازه** در `mpp/dashboard_ui.py` (منوی ۱۴): داشبورد عضویت، فهرست ربات‌ها،
  فهرست گروه‌ها، ماتریس عضویت، مرکز تخصیص، تحلیل همکاری، مرکز خطاها — با همان CSS و RTL؛
  ۲۲ پنل قبلی دست‌نخورده ماندند (۲۹ پنل).
- **گیت اجازهٔ تلگرام:** بررسی توکن، تست اتصال و بررسی دستی گروه بدون `allow_telegram`
  اجرا نمی‌شوند و پاسخ صریح «اجرا نشد — نیاز به اجازهٔ مالک» می‌گیرند.
- **سرویس:** `owner_release_task` و `owner_reassign` در `mpp/cooperation/service.py`
  (با Audit و همان قواعد سقف/انقضا) و `BotAdminService.set_label` برای ویرایش نام ربات.
- **تست:** `pytest tests/test_membership_command_center.py` → **۱۶ passed**؛
  `pytest tests -q` → **۱۰۳۷ تست، ۰ شکست** (`exit 0`)؛ `ruff check .` → `All checks passed`؛
  `python -m compileall -q mpp tests` → `exit 0`. نتیجهٔ واقعی در
  `docs/reports/mpp-phase4-2026-12-10.md`.

### Added — فاز ۲: ماتریس عضویت (گروه × ربات) و توزیع با امتیاز

- **چرا:** در ۱۳۹ گروه واقعی، `coop_group_bots` خالی بود و `coop_groups` فقط یک
  وضعیت کلی داشت؛ «کدام ربات در کدام گروه هست» هیچ‌جا ثبت نمی‌شد و مأموریت
  بدون پاسخ واقعی Bot API بسته می‌شد. ۱۲۴ گروه هم شناسهٔ قابل‌بررسی
  (`@نام` یا `chat_id`) نداشتند و بی‌صدا در صف می‌ماندند.
- **مهاجرت v32 (`migrations._membership_engine`) — فقط افزودنی:** سه جدول تازهٔ
  `bot_group_memberships` (منبع حقیقت هر خانه)، `membership_checks` (تاریخ
  فقط‌افزودنی بررسی‌ها) و `membership_events` (تغییر وضعیت)؛ ستون‌های تازه در
  `coop_groups` (`id_kind`, `priority`, `difficulty`, `last_checked_at`,
  `next_check_at`)، `coop_bots` (`token_state`, `last_error_code`) و `coop_tasks`
  (`expires_at`, `completed_at`, `released_at`, `release_reason`, `score`)؛
  دو ایندکس. ردیف‌های قدیمی `coop_group_bots` کپی می‌شوند و آن جدول برای پنل
  دسکتاپ دست‌نخورده می‌ماند. `destinations`، `helpers` و `helper_tasks` هیچ
  تغییری نمی‌گیرند.
- **`id_kind`:** `id_kind_of(external_id, invite_link)` هر گروه را به
  `username` / `chat_id` / `invite` / `unknown` تقسیم می‌کند. فقط دو حالت اول
  مأموریت می‌گیرند؛ بقیه در «نیازمند اصلاح» می‌آیند تا مالک شناسه را درست کند
  (روی کپی دیتابیس واقعی: ۱۵ `chat_id`، ۱۲۴ `unknown`).
- **موتور:** `mpp/cooperation/matrix.py` — `scan_group`/`scan_due` هر خانه را با
  `BotMembershipVerifier.verify_bot` (Bot API، توکن همان ربات) می‌سنجد، تاریخچه
  می‌نویسد، رویداد تغییر می‌سازد و به `coop_group_bots` آینه می‌کند.
  `mpp/cooperation/recovery.py` پاسخ خام را به تصمیم تبدیل می‌کند
  (`bot_removed`, `missing`, `flood_wait`, `token_invalid`, `no_rights`,`unknown`).
- **`getChat` و `my_chat_member`:** `BotMembershipVerifier.check_chat` پیش از بررسی
  هر خانه یک‌بار خودِ چت را می‌پرسد، تا «گروه حذف شده» و «دسترسی کافی نیست» از
  «ربات نیست» جدا شوند (`recovery.classify_chat`)؛ خطای شبکه با کد `network`
  ثبت می‌شود و دلیل `api_unavailable` می‌گیرد، بدون نوشتن هیچ حکم. آپدیت
  `my_chat_member` با `MembershipMatrix.apply_chat_member` مستقیم در ماتریس نوشته
  می‌شود (ربات حذف‌شده = `bot_removed` + رویداد). **منبع آپدیت هنوز وصل نیست**؛
  وب‌هوک فاز ۳ باید آن را صدا بزند و تا آن روز اسکن دوره‌ای پشتیبان است.
- **توزیع:** `mpp/cooperation/distribution.py` امتیاز گروه را از تعداد ربات
  غایب، اولویت مالک، کهنگی بررسی، سختی و انتظار می‌سازد (وزن‌ها از تنظیمات)؛
  `_free_group_ids` جای `ORDER BY RANDOM()` را گرفت. سقف‌های
  `max_open_tasks_per_helper`/`max_daily_tasks` (۰ = بی‌سقف) هم روی مسیر
  تحویل مأموریت بعدی اعمال می‌شوند.
- **آزادسازی خودکار:** `release_expired` زودترینِ `expires_at`/`deadline_at` را
  می‌گیرد و `CooperationHealth.tick` در `_maintenance_loop` (کنار
  `onboarding.verify_due`) مأموریت منقضی را برمی‌گرداند و گروه‌های سررسیده را
  اسکن می‌کند؛ مأموریت کسی که پاسخ نمی‌دهد گروه را قفل نمی‌کند.
- **تست واقعی:** `python -m pytest tests -q --deselect
  "tests/test_admin_bot.py::test_verified_five_hands_out_the_next_five_and_then_the_code"`
  → ۹۷۹ passed، ۱ skipped (سطح فایل)، ۱ deselected، ۶۹۰ ثانیه، exit 0.
  `python -m ruff check .` → All checks passed.
  مهاجرت روی کپی دیتابیس واقعی: `31 -> 32`، اجرای دوم بی‌اثر، شمارش‌ها یکسان.
  تست استثناشده از قبل روی برنچ پایه هم بدون شبکه هنگ می‌کند (K-093)، پس با
  فاز ۲ مرتبط نیست و در همین تغییر رفع نشد.
### Added — فاز ۳: منوی همکاری در ربات، پنج دکمهٔ مأموریت، گزارش همکار و صف اعلان (فاز ۲.۵)

- **چرا:** فاز ۲ ماتریس و توزیع را ساخت، اما داوطلب فقط «انجام شد» و «وظیفهٔ بعدی»
  داشت: پیشرفت، لینک پروفایل ربات، سه گزارش واقعی، وضعیت خود، رتبه و اعلان بیرون از
  چت نبود. گزینهٔ «قبول نمی‌کند» در working tree گروه را حذف می‌کرد که خلاف تصمیم
  مالک است (گزارش کاربر گروه را دائمی غیرفعال نمی‌کند).
- **مسیریاب مشترک:** `mpp/cooperation/router.py` — یک تابع `handle` که ربات مدیر و
  همهٔ زیرربات‌ها صدا می‌زنند؛ هر دکمه یک متد سرویس دارد و هیچ دکمهٔ بی‌بک‌اند نیست.
- **سرویس‌های تازه:** `report_issue` (سه دلیل: `refuses_bots`/`bad_link`/`admin_denied`)،
  `skip_task`، `decide_report`، `report_rows`، `helper_status`، `leaderboard`.
  گزارش، گروه را `needs_review` می‌کند و **هرگز غیرفعالش نمی‌کند**؛ مأموریت با
  `release_reason='reported'` بسته می‌شود تا همکار فوراً آزاد شود (سقف باز‌بودن
  مأموریت‌ها مانعش نشود). تنها گزارش، تأیید عضویت نیست: ماتریس فقط با Bot API نوشته
  می‌شود.
- **رابط ربات:** منوی شش‌گزینه‌ای + بازگشت + «ارتباط با مدیریت» (سازگار با تست‌های
  موجود)، پیشرفت «X از Y ربات تأیید شد»، دکمهٔ لینک هر ربات، پنج دکمهٔ مأموریت
  (`co:ok`, `co:reject`, `co:badlink`, `co:denied`, `co:skip`) و صفحهٔ گزارش مدیر
  (`co:reports`, `co:accept:<id>`, `co:dismiss:<id>`). `co:next` قدیمی هنوز پذیرفته
  می‌شود تا دکمه‌های کهنهٔ داخل چت‌ها کار کنند.
- **اعلان صف‌شده (فاز ۲.۵):** `mpp/cooperation/notify.py` + جدول `coop_notifications`
  با `dedupe_key` یکتا. فرستنده فقط از `App._maintenance_loop` (`notifier.tick`)
  اجرا می‌شود، نه از مسیر درخواست کاربر. اعلان مدیر: گزارش باز، توکن نامعتبر،
  مأموریت معطل، حذف ربات از گروه. اعلان همکار: انقضا، تأیید دستی مدیر، تصمیم گزارش.
  سوئیچ‌ها: `coop.notify_enabled` و `coop.notify_admin` (خاموش = ردیف `skipped`).
- **داده:** مهاجرت **v33** (`coop_reports`, `coop_notifications`)، فقط افزودنی؛
  `SCHEMA_VERSION` ۳۲ → ۳۳. دیتابیس واقعی مالک هنوز ۳۱ است؛ اولین اجرای نسخهٔ تازه
  مهاجرت ۳۲ و ۳۳ را اعمال می‌کند (پیش از آن بکاپ خودکار).
- **تست:** `tests/test_coop_bot_flow.py` — **۱۸ تست** (هر دکمه، هر سه گزارش، ضدتکرار،
  تصمیم مدیر، آزادشدن همکار، اعلان صف، خاموش‌کردن، زیرربات). دو تست فاز ۲ که
  `co:next` را در کیبورد مأموریت می‌خواستند به `co:skip:` به‌روز شدند (همان رفتار،
  با شناسهٔ مأموریت در callback).
- **نتیجهٔ واقعی:** `pytest tests` → **۱۰۲۱ passed**، ۰ failed، ۰ error، ۲۷۱ ثانیه،
  exit 0؛ `ruff check .` → exit 0؛ `scan_secrets.py --worktree` → clean، exit 0.

## [Unreleased] — ۲۰۲۶-۱۲-۰۹

### Added — ریشهٔ پر شدن صف: مقصد مرده بعد از ۵ خطای دسترسی از چرخهٔ ارسال کنار می‌رود

- **چرا:** همهٔ ۱۸۲۲ خطای ۷ روز گذشته `PERMISSION_DENIED` بود و ۸۸۱ مورد
  `PERMISSION_UNKNOWN`؛ هیچ‌کدام از ۱۴۲ مقصد حتی یک ارسال موفق نداشت و هر پست جدید
  دوباره به همهٔ ۱۱۷ مقصد فن‌اوت می‌شد و همان خطا را تکرار می‌کرد. TTL جلوی صف
  را گرفت، اما منبعش این بود.
- **کد:** `Destination.consecutive_failures` + `blocked_at` (مهاجرت v31، فقط
  `ALTER TABLE ADD COLUMN`)، `[maintenance] destination_fail_limit = 5`؛
  `DeliveryManager.note_destination_outcome()` خطاهای عضویت/دسترسی را می‌شمارد،
  در سقف گروه را `enabled=False` می‌کند و `AuditLog` با اکشن
  `destination_blocked` می‌نویسد. ارسال موفق شمارنده را صفر می‌کند. خطاهای موقت
  (`FLOOD_WAIT`, شبکه) هرگز گروه را کنار نمی‌گذارند و ردیفی حذف نمی‌شود.
- **بازگشت دستی:** `mpp unblock-destinations [--list] [--destination ID] [--apply]`
  (پیش‌فرض dry-run) + اکشن `destination_unblocked`.
- **آمار جدا:** `monitoring_summary()["permission_retired_destinations"]`، مستقل از
  `blocked_destinations` (توقف اعتباری مشتری).
- **تست:** `tests/test_destination_guard.py` ۷ passed (۴ خطا بدون کنارگذاری، ۵ خطا
  = کنارگذاری + ممیزی، `CHAT_NOT_FOUND` هم می‌شمارد، موفقیت شمارنده را صفر می‌کند،
  `FLOOD_WAIT` هرگز کنار نمی‌گذارد، dry-run تغییری نمی‌دهد، تحویل‌های `pending`
  حذف نمی‌شوند)؛ کل مجموعه **۹۸۶ passed**؛ `ruff` سبز.

### Fixed — استارت خودکار ویندوز: موتور سالم کشته می‌شد و زنجیرهٔ بوت آزمایش نشده بود

- **چرا:** مالک گفت بعد از بوت موتور بالا نمی‌آید. شاهدها: تسک `MPP-Autostart`
  ساعت ۲۰:۳۴ ساخته شد ولی آخرین بوت ۱۶:۳۰ بود (هیچ اجرای بوت واقعی وجود ندارد)؛
  `AutoAdminLogon` خالی و `master.key` با DPAPI هدر (`01 00 00 00 d0 8c 9d df`)
  یعنی تا لاگ‌ون هیچ موتوری نمی‌تواند قفل دیتابیس را باز کند؛ و `watchdog.log`
  شش ری‌استارت ۱۷:۵۵–۱۸:۴۹ با «no cycle breadcrumb after 516–601s» داشت، چون
  `sync()` اولیه (شش وب‌هوک با تایم‌اوت ۴۵s) حلقه را ۴–۵ دقیقه عقب می‌انداخت و
  breadcrumb نوشته نمی‌شد.
- **کد:** `mpp/hybrid/engine.py` — `sync()` اولیه به `_schedule_sync()` (thread جدا)
  منتقل شد؛ رفتار همگام‌سازی/وب‌هوک عوض نشده، فقط حلقه از ثانیهٔ اول زنده است.
- **ویندوز:** `mpp-autostart.ps1` بعد از `Start-Process` تا ۹۰ ثانیه وجود پروسه را
  تأیید می‌کند و در صورت شکست `exit 1` می‌دهد؛ `register-autostart-task.ps1`
  تریگر `AtStartup+60s` + `AtLogOn+45s`، `RestartCount=3`/۲ دقیقه، cwd مطلق و
  `IgnoreNew` دارد.
- **تأیید:** کشتن PID 18480 و اجرای همان VBS استارتاپ → PID 23836 در ۰۹:۱۹:۱۵؛
  اجرای دوبارهٔ تسک → «engine already running (pid 23836, heartbeat 5s) - nothing to do»؛
  breadcrumb هر ~۳۵ ثانیه تازه؛ watchdog هیچ ری‌استارتی نکرد؛ تحویل ۳۱۵۴–۳۱۵۷ به تلگرام رسید.
  `pytest tests/test_hybrid_engine.py` → **۱۱ passed**؛ `ruff` سبز.
- **بیلد نصب‌شده (T-097، ۱۰:۴۰):** `dist/MPP/mpp.exe` (۱۹٬۵۳۹٬۰۷۳ بایت،
  `sha256 9e9a7085ca6e58f2…`) روی `%LOCALAPPDATA%\MultiPlatformPublisher\mpp.exe`
  کپی شد؛ بکاپ نسخهٔ قبلی (`sha256 c2f677de…`) در
  `logs/app-backup-20261209-103934`. `_internal` دست نخورد (زیرمجموعهٔ دقیق فایل‌های
  بیلد تازه، همان اندازه‌ها) تا کتابخانه‌های PySide6 نصب‌شده حفظ شوند.
  استارت از همان VBS استارتاپ → PID 14864 (۱۰:۴۴:۳۸)، لاگ
  `started the engine (logon autostart), pid 14864`؛ heartbeat هر ~۳۰ ثانیه؛
  watchdog در ۱۰:۴۵ و ۱۰:۵۰ هیچ ری‌استارتی نکرد؛ هیچ خط `stalled` از بیلد تازه نبود.
  **تست‌نشده:** بوت واقعی ویندوز (T-099).

## [Unreleased] — ۲۰۲۶-۱۲-۰۸

### Added — گزارش‌های مالک: قطعی تونل و خلاصهٔ روزانه

- **چرا:** وقتی تونل می‌مرد تنها رد پا یک خط لاگ بود و مالک در چت چیزی نمی‌دید؛
  و هیچ خلاصهٔ روزانه‌ای از تحویل/خطا/رسید نبود.
- **تونل:** `mpp/ops/tunnel_watch.py` فقط خطای «شنونده نیست» را می‌شناسد
  (`WinError 10061`/`ConnectionRefused`/timeout/`URLError`) نه هر خطای شبکه؛
  حداکثر یک اعلان هر ۳۰ دقیقه + یک پیام «برگشت»؛ ارسال **مستقیم** (بدون پروکسی)
  انجام می‌شود تا از همان مسیر خراب رد نشود؛ اگر ارسال مستقیم هم نشد، در لاگ و
  `hybrid.status()["tunnel"]` (پس در `/status`) دیده می‌شود.
- **خلاصهٔ روزانه:** `mpp/ops/daily_digest.py` — ساعت پیش‌فرض ۹ تهران
  (قابل تغییر با `MPP_DIGEST_HOUR` و `MPP_DIGEST_TZ_MINUTES`)؛ آمار ۲۴ ساعت،
  رسیدهای تاییدنشده، قطعی تونل، خطاهای پرتکرار، آخرین ضربان؛ یک بار در روز
  (نشانه در `data/ops/daily-digest.json`، پس ری‌استارت دوباره نمی‌فرستد).
- **اتصال:** یک خط در `_maintenance_loop` (`mpp/app.py`) → `run_due_report(self)`.
- **کپشن (K-085):** `branding.fit_html` کپشن بلند را در مرز تگ/entity می‌برد و
  تگ‌های باز را می‌بندد؛ دیگر پیام خوشامد بلندتر از ۱۰۲۴ کامل رد نمی‌شود.
- **تست:** `tests/test_ops_report.py` → ۷ تست (تشخیص خطا، throttle/برگشت،
  برش کپشن، یک‌بار-در-روز بودن digest).

### Fixed — دور امنیتی: خطاهای بی‌صدا، جاب‌های کهنه، اعلان تکراری

- **چرا:** ریویو نشان داد ۵۵ بلوک `except Exception` هیچ اثری از خطا نمی‌گذاشتند؛
  جاب‌های `done` تا ابد در D1 می‌ماندند؛ و هر همکار تازه یک اعلان
  «لینک آزاد نیست» به مالک می‌فرستاد.
- **کد:** هر بلوک بی‌صدا حالا یک `log.debug(..., exc_info=True)` دارد و **همان**
  رفتار قبلی (`return`/`continue`/`pass`) را حفظ می‌کند؛ `_tunnel_task` تسک را
  تا پایان نگه می‌دارد و خطایش را `log.warning` می‌کند؛ cron ابری
  `DELETE FROM jobs WHERE state='done' AND updated_at < now-7d` را اجرا می‌کند؛
  `notifyAdminsOnce` در `cloud/src/coop.js` با نشانه در `bot_events` حداکثر یک
  اعلان در ساعت می‌فرستد.
- **تست:** `pytest` → **958 passed** (۳ تست تازه در `tests/test_html_escaping.py`)،
  `node --test` → **36 passed** (تست prune با ۵ جاب و تست throttle)، `ruff` سبز.
  ورژن ابری: `45fdaadf-c1d7-4229-9a2c-1accdf94e8bc`.
- **یادداشت:** HTML موجود در پنل مشتری و hub از قبل escape می‌شد؛ تست تازه این را
  قفل می‌کند (نقش نام مشتری/پلن با `<` و `&`).

### Added — روشن‌شدن خودکار با لاگ‌ون ویندوز

- **چرا:** مالک بعد از هر بوت باید دستی `run --confirm-live` می‌زد؛ VBS قبلی
  قبل از بالا آمدن تونل اجرا می‌شد و هیچ تلاش دوباره‌ای نداشت.
- **تسک:** `MPP-Autostart` (AtLogOn، تأخیر `PT1M15S`، `IgnoreNew`، InteractiveToken)
  → `mpp-autostart.ps1`: اگر `127.0.0.1:10808` گوش نمی‌دهد v2rayN را باز می‌کند،
  تا ۹۰ ثانیه صبر می‌کند، بعد **فقط یک** موتور بالا می‌آورد.
- **تک‌بار اجرا:** پروسهٔ زنده + breadcrumb تازه (`<120s`) → «nothing to do».
- **VBS استارتاپ** هم به همان اسکریپت وصل شد (تأخیر ۹۰ ثانیه) تا مسیر دومی
  برای ساخت موتور دوم نباشد.
- **watchdog:** تسک پنج‌دقیقه‌ای بازسازی شد (`Next Run Time` واقعی گرفت)، چون
  نسخهٔ LogonTrigger تا لاگ‌ون بعدی خنثی می‌ماند.
- **تأیید:** اجرای دستی تسک با موتور خاموش → `started the engine (logon autostart)`،
  PID تازه، `/health` = online؛ اجرای دوم → `engine already running (pid …, heartbeat 7s)`
  و یک پروسه؛ کشتن موتور → watchdog `started the engine (process was not running)`؛
  شاخهٔ تونل بسته با پورت ساختگی → `tunnel port 10899 is closed … was not found`.

### Fixed — ریویو: سه خطای کم‌ریسک که درجا بسته شدند

- **چرا:** ریویو کد ابری سه ایراد واقعی داد: ورودی پورت پنل که خطا می‌داد و
  پیام نمی‌فرستاد، لینک همکاری که از قطعهٔ `?startgroup=1` یک لینک بی‌مصرف
  می‌ساخت، و تخصیص هم‌زمان دو لینک به یک نفر که به خطای ایندکس یکتا می‌خورد.
- **کد:** `reportEdgeFailure` در `cloud/src/light.js` (خطای پنل/همکاری به چت
  گزارش می‌شود، نه فقط `last_error`)؛ اعتبارسنجی بیشتر در `normalizeLink`؛
  گرفتن خطای تخصیص و برگرداندن همان لینک قبلی در `claimLink`.
- **تست:** `node --test` → **34 passed** (دو تست تازه).

### Added — لینک‌های همکاری: هر همکار یک لینک، از ابر

- **چرا:** مالک نمی‌تواند ربات را در ۱۴۴ گروه خودش ادد کند؛ می‌خواهد هر کسی روی
  «همکاری ما» زد یک لینک بگیرد. مسیر قبلی متن «کد تخفیف/پاره وقت/۵ گروه» می‌داد
  و وانمود می‌کرد وظیفه تخصیص می‌دهد.
- **ابر:** `cloud/src/coop.js` + مهاجرت `0003_coop_links.sql`. دکمه‌های `h:help`،
  `h:join`، `h:more`، `co:*` و متن «همکاری با ما» و `/help_us` در لبه پاسخ
  می‌گیرند: فقط یک لینک، یک جملهٔ راهنما، دکمهٔ کپی (`copy_text`) و باز کردن.
- **تحویل یکی‌یکی:** لینک آزاد با `UPDATE … WHERE assigned_user_id=''` اتمیک
  برداشته می‌شود؛ هر کاربر همیشه لینک خودش را می‌بیند (حتی در تپ دوباره)؛
  وقتی آزاد نماند پیام «فعلاً لینک آزاد نیست» + اعلان به `admin_ids`.
- **پنل:** «🤝 لینک‌های همکاری» داخل پنل ابری — شمارندهٔ «مانده»، افزودن با پیست
  (نرمال‌سازی `t.me/…`، `+hash`، `?startgroup=`)، ویرایش، حذف با تأیید،
  فعال/غیرفعال، بالا/پایین، و وضعیت هر لینک (آزاد / تحویل به چه کسی و چه زمانی /
  تعداد دست‌دادن).
- **تست:** `node --test` در `cloud/` → **32 passed** (۸ تست تازهٔ لینک همکاری)؛
  `pytest tests/test_admin_bot.py tests/test_hybrid_commands.py tests/test_hybrid_engine.py`
  → **37 passed**؛ `ruff` سبز.
- **تأیید واقعی (موتور خاموش):** سه لینک از پنل اضافه شد؛ `1001 → +CoopLink01`،
  `1002 → +CoopLink02`، `248157325 → coopbot?startgroup=1`، تپ دوبارهٔ `1001`
  همان لینک اول را داد، و نفر چهارم (`1003`) `فعلاً لینک آزاد نیست` گرفت؛
  `coop_links` سه ردیف با `deliveries` ۴/۲/۲ داشت، `coop_deliveries` هشت ردیف
  شد و `bot_events.answered` از ۲۷ به ۴۸ رسید (هر آپدیت تست دوبار ارسال شد،
  پس اعداد زوج‌اند). لینک‌های تستی پس از سنجش از D1 پاک شدند.
- **بکاپ:** `data/backups/mpp-20261208-200521-before-coop-links.db` (`integrity_check=ok`).

### Added — پنل مدیریت داخل ربات، مستقل از کامپیوتر

- **چرا:** مالک گفت مدیریت را فقط از داخل ربات انجام می‌دهد و پنل وب ۱۲۷.۰.۰.۱
  به کارش نمی‌آید. پیش از تغییر، سنجش واقعی (موتور خاموش + بروزرسانی واقعی
  وب‌هوک برای هر بخش `adm:` و `m:`) نشان داد **هیچ** بخشی از پنل در ابر پاسخ
  نمی‌گیرد: هر ۱۵ بخش `adm:*` و `m:*` و `/start` ربات مدیر به جاب تبدیل می‌شدند
  (`bot_events`: `answered` بدون تغییر، `bot_update` در صف) و کاربر فقط
  «⏳ درخواست ثبت شد» می‌گرفت.
- **ابر:** `cloud/src/admin.js` + مهاجرت `0002_admin_state.sql` — پنل کامل در
  Worker: وضعیت، مشتری‌ها (فهرست/جزئیات/تعلیق/فعال/تمدید)، تعرفه‌ها (فعال/قیمت/
  مدت)، پرداخت (نمایش و ویرایش کارت)، صف ابر (تلاش دوباره/حذف)، تأییدها،
  لینک ربات‌ها، مقاصد. دسترسی فقط برای `admin_ids` همان مالک و فقط روی ربات مدیر.
- **مسیر صف‌شده:** هر نوشتن همان لحظه در D1 اعمال می‌شود و یک جاب
  `admin_command` هم صف می‌شود؛ `mpp/hybrid/commands.py` آن را با همان سرویس‌های
  پنل محلی روی دیتابیس ویندوز اعمال می‌کند تا ابر و محلی یکی شوند.
- **تست:** `node --test` در `cloud/` → **24 passed** (۷ تست تازهٔ پنل)؛
  `pytest tests/test_hybrid_commands.py tests/test_hybrid_engine.py tests/test_hybrid.py -q`
  → **26 passed**؛ `ruff check mpp tests` → `All checks passed`.
- **تأیید واقعی:** `wrangler deploy` → نسخهٔ `1e4c8e46-6947-4b24-98ce-1d746d9e5fee`؛
  با موتور `stale` پنج تپ (`/start`, `adm:cu:0`, `adm:q:0`, `adm:pay`, `adm:lk`)
  و سپس چهار تپ دیگر همه `answered` شدند و **هیچ جاب تازه‌ای** ساخته نشد؛
  نوشتن قیمت تعرفه یک جاب `admin_command` ساخت و بعد از روشن‌شدن موتور
  `state=done` و `result_json={"code":"basic","price_toman":4000000}` شد.
- **بکاپ:** `data/backups/mpp-20261208-193111-before-cloud-admin.db`،
  `integrity_check=ok`، ۵٬۸۱۶٬۳۲۰ بایت.

### Fixed — پایداری همیشگی: چرا «هر سری خاموش» بود

- **چرا:** مالک می‌گوید سرویس هر بار باید دستی روشن شود. لاگ و شواهد واقعی سه علت دادند:
  ۱) `urllib` پروکسی سیستم ویندوز را می‌گرفت؛ با خاموش‌بودن تونل، هر تماس ابری
  `WinError 10061` می‌داد (۷۹۷ بار در `mpp.log`)، پس ابر موتور را آفلاین می‌دید؛
  ۲) heartbeat در همان thread پردازش جاب بود؛ یک جاب ادمین/شبکه‌ای بلاک‌شده ضربان را
  قطع می‌کرد و پروسهٔ زنده «آفلاین» نشان داده می‌شد؛
  ۳) وقتی تونل در حین `sync` قطع بود، وب‌هوک ست نمی‌شد و ربات روی polling محلی می‌ماند،
  یعنی با خاموشی ویندوز خاموش می‌شد.
- **کد:** `CloudClient` با `direct_opener()`؛ thread مستقل heartbeat + `_watchdog` +
  `data/engine-alive.json`؛ `run_coroutine_threadsafe` با timeout برای update مدیر؛
  cron ابری `ensureWebhooks` + `PUBLIC_ORIGIN` که وب‌هوک ربات‌ها را خودش ترمیم می‌کند.
- **ویندوز:** `scripts/windows/mpp-watchdog.ps1` و `install-watchdog.ps1`؛ تسک
  `MPP-Watchdog` هر ۵ دقیقه اجرا می‌شود و موتور مرده/قفل‌شده را ری‌استارت می‌کند.
- **تست:** `pytest tests/test_hybrid_engine.py tests/test_hybrid.py -q` → **18 passed**؛
  `ruff check mpp tests` → `All checks passed`؛ `node --test` در `cloud/` → **17 passed**.
- **بکاپ:** `data/backups/mpp-20261208-175829-before-alwayson.db`، `integrity_check=ok`.
- **تأییدنشده:** deploy ابری و تست «موتور خاموش + پاسخ ربات» (T-074، T-078).

### Added — دانلودر لینک در ربات مدیر (`/dl`، `/mp3`، هر لینک)

- **چرا:** مالک می‌خواهد همان رباتی که مدیر با آن کار می‌کند، لینک بگیرد و فایل تحویل بدهد
  (اینستاگرام، یوتیوب، تیک‌تاک، فایل مستقیم) و برای آهنگ فقط صدا بگیرد.
- **فقط افزودنی:** ماژول تازهٔ `mpp/downloader.py`، دو دستور تازه `/dl` و `/mp3`، و پاسخ خودکار
  به هر لینکی که مدیر به ربات می‌فرستد. هیچ دستور، منو، دکمه یا مسیر قبلی حذف یا تغییر نکرد؛
  متن بدون لینک همان مسیر قبلی `control_panel.admin_home` را می‌رود.
- **پیکربندی تازه:** بخش `[downloader]` (`enabled`, `max_mb` ≤ ۵۰, `directory`,
  `timeout_seconds`, `audio_format`, `keep_hours`) با پیش‌فرض فعال؛ سقف `max_mb` همان سقف
  آپلود Bot API است و فایل بزرگ‌تر پیش از دانلود رد می‌شود.
- **وابستگی اختیاری:** `yt-dlp` در extras با نام `downloader` ثبت شد (`pip install "mpp[downloader]"`).
  فایل مستقیم بدون آن هم کار می‌کند. روی این ماشین نصب شد: `yt-dlp 2026.12.06`.
- **تست واقعی ۱ (فایل مستقیم، شبکه):**
  `MediaDownloader(cfg.root, cfg.downloader).fetch("https://www.w3.org/Icons/w3c_home.png")` →
  `REAL_DOWNLOAD_OK photo image/png 1848`.
- **تست واقعی ۲ (سایت، از تونل مالک):** دانلود آهنگ یوتیوب با پروکسی
  `socks5h://127.0.0.1:10808` → `REAL_SITE_DOWNLOAD_OK audio 3449447 … .m4a`.
- **تست واحد بدون شبکه:** `.venv/Scripts/python.exe -m pytest tests/test_downloader.py -q` →
  **14 passed**؛ `.venv/Scripts/python.exe -m ruff check mpp/ tests/test_downloader.py` →
  `All checks passed`؛ `pytest tests/test_admin_bot.py -q` → **19 passed** (هیچ مسیر قبلی نشکست).
- **تأیید نشده:** آپلود واقعی فایل داخل چت تلگرام با چشم دیده نشده (نیازمند اجرای ربات و
  ارسال دستی لینک)؛ `ffmpeg` روی این ماشین نیست، پس `/mp3` فعلاً m4a می‌دهد نه mp3.

### Fixed — ریشهٔ واقعی «PERMISSION_DENIED»: پروکسی خراب بود، نه مجوز مقصد

- **مشکل:** `[telegram] proxy_url` خالی بود و `[proxy]` آن را به
  `socks5h://127.0.0.1:11000` (هستهٔ xray خود اپ) نگاشت می‌کرد؛ آن مسیر به
  `api.telegram.org` نمی‌رسد (`SSL: UNEXPECTED_EOF_WHILE_READING`، K‑058). نتیجه:
  هیچ تماس Bot API برقرار نمی‌شد، بررسی مجوز `denied/unknown` برمی‌گرداند و صف با
  `PERMISSION_DENIED` در `needs_manager_review` تخلیه می‌شد.
- **راه‌حل (پیکربندی محلی، خارج از مخزن):** `[telegram] proxy_url` روی کلاینت سالم مالک
  (`socks5h://127.0.0.1:10808`) pin شد. `config/settings.toml` در `.gitignore` است؛ هیچ
  فایل tracked تغییر نکرد.
- **شاهد زنده:** `getMe` هر دو ربات موفق شد. اسکن ۱۵۵ مقصد فعال با هر دو ربات: **۲۷۹**
  پاسخ `Bad Request: chat not found` و فقط **۱** مقصد که ربات در آن عضو است — یعنی
  مانع باقی‌مانده «عضویت ربات در گروه» است، نه کد. یک ارسال واقعی از موتور: تحویل
  `#144` → `published` با `remote_id=7721`.
- **محدودیت تازه:** پیام‌های ذخیره‌شدهٔ منبع (۹۱۹–۹۲۱) دیگر در کانال نیستند؛ فوروارد
  واقعی با `FORWARD_SOURCE_DELETED` برمی‌گردد (تحویل‌های `#140`/`#142`). برای اثبات
  انتشار، مسیر کپی با override موقت `forward_mode="copy"` در همان تست اجرا شد؛
  پیکربندی پروژه همچنان `forward` است.
- **فرمان تست:** `.venv/Scripts/python.exe /tmp/mpp_e2e_round2.py` → `job=9`، تحویل
  `#144` `published` (`remote_id=7721`)، تحویل `#145` `needs_manager_review (PERMISSION_DENIED)`.

## [Unreleased] — ۲۰۲۶-۱۲-۰۷

### Fixed — عکس پروفایل ربات‌ها و دکمه‌های بی‌صدای لبه

- **مشکل ۱ (عکس اعمال نشده):** مسیر `setMyProfilePhoto` سالم بود، اما هیچ سطحی که
  مالک روزمره استفاده می‌کند دکمهٔ اجرای آن را نداشت؛ فقط پنل Tkinter (`admin/desktop.py`)
  آن را صدا می‌زد. عکس در `profile.photo` نشسته بود و هرگز ارسال نشد.
  - **راه‌حل:** دکمهٔ «🎭 اعمال نام و عکس پروفایل» در کنسول وب (اکشن
    `sub-bot-profile-apply`) و «اعمال نام و عکس پروفایل» در Studio (`SubBotsPage`).
    عکس و بیو و نام برای هر ربات به‌صورت یک‌جا اعمال و خطای عکس (`photo_error`)
    جدا در toast گزارش می‌شود. یک‌بار برای هر ۵ ربات زیرمجموعه اجرا و تأیید شد
    (`setMyName`, `setMyShortDescription`, `setMyDescription`, `setMyProfilePhoto`).
- **مشکل ۲ (ربات ابری فقط سلام):** در لبه دو بن‌بست بی‌صدا بود:
  - دکمه‌های reply-keyboard (مثل «منوی اصلی») به‌صورت **متن ساده** می‌آیند، نه
    کامند و نه callback؛ به موتور می‌رفتند و تا روشن‌بودن رایانه ربات کر بود.
    حالا در لبه با `buttonView` پاسخ داده می‌شوند.
  - دکمهٔ `sb:<id>` بدون پاسخ محلی، پیام **خالی** می‌فرستاد (تلگرام رد می‌کند) پس
    تک ضربه بی‌اثر بود؛ حالا کار در صف می‌نشیند و اگر موتور آفلاین باشد پیام
    «⏳ این بخش روی سیستم پردازش اجرا می‌شود…» با دکمهٔ پشتیبانی می‌آید.
  - دو تست تازه در `cloud/test/worker.test.mjs` هر دو مسیر را قفل می‌کند.

> اعمال این تغییر روی ربات ابری نیازمند `wrangler deploy` در پوشهٔ `cloud` است؛
> تا آن زمان رفتار لبه همان نسخهٔ قبلی است.

### Changed — claim نگه‌داشته‌شده در لبه: همان سرعت با کسری از درخواست‌های Worker

- **مشکل:** موتور هر ثانیه یک‌بار `/engine/claim` می‌زد؛ با صف خالی همان تماس تکرار
  می‌شد و روزی حدود **۸۶٬۴۰۰ درخواست** فقط برای claim مصرف می‌شد (سقف پلن رایگان
  Workers: ۱۰۰٬۰۰۰ در روز) — یک روز شلوغ می‌توانست سهمیه را تمام کند.
- **راه‌حل بدون کند شدن:** `claim` حالا `wait_seconds` می‌گیرد و Worker همان درخواست را
  باز نگه می‌دارد؛ تا رسیدن کار (یا سقف ۱۰ ثانیه) هر ۶۰۰ms یک خواندن D1 می‌زند و با
  دیدن کار فوراً جواب می‌دهد. هر probe یک کوئری است، پس یک claim هشت‌ثانیه‌ای حدود
  **۱۴ کوئری** می‌زند (سقف D1: ۵۰ کوئری در هر invocation). مصرف idle به حدود
  **۹٬۶۰۰ درخواست در روز** (~۸۹٪ کمتر) می‌رسد و تأخیر تپ همان ~۰٫۶ ثانیهٔ probe می‌ماند.
- `CloudClient.claim(limit, wait_seconds)` و `CloudConfig.claim_wait_seconds = 8`؛
  `claim_interval_seconds = 0.5` حالا فقط فاصلهٔ بین دو claim نگه‌داشته‌شده است.
- **ضدسوءاستفاده:** اگر Worker قدیمی/بدون hold فوراً جواب بدهد، موتور `_held=False`
  می‌شود و به فاصلهٔ یک‌ثانیه‌ای برمی‌گردد تا حلقهٔ تنگ سهمیه را نسوزاند؛ همچنین
  `_claim_wait` هرگز از `request_timeout - 4` بیشتر نمی‌شود.
- **تست:** `pytest tests/test_hub_brand.py tests/test_hybrid.py tests/test_hybrid_engine.py
  tests/test_hub.py -q` → ۶۵ passed؛ `ruff check mpp tests` سبز؛ `npm test` در `cloud/`
  → ۱۳/۱۳ (تست تازهٔ «a held claim answers as soon as a job is enqueued»). انتشار Worker
  نسخهٔ `f1eb7035-cc48-4158-b5f6-f1773a6a5d69`. اندازه‌گیری واقعی روی همان Worker:
  claim با `wait_seconds=2` و صف خالی **۴٫۷۳ ثانیه** طول کشید و ۰ کار برگرداند
  (پیش از این فوراً برمی‌گشت).
- **مبلغ دوزبانه:** دکمه‌های خرید و صفحهٔ پرداخت امتحان یار حالا هر مبلغ را هم ریال و هم
  تومان نشان می‌دهند: «2,500,000 ریال (250,000 تومان)».
- تست واقعی در چت تلگرام (تپ و سرعت پاسخ) انجام نشده است.

### Changed — یک زبان بصری تازه برای کنسول وب و MPP Studio

- **منبع تصمیم:** مالک پوشهٔ طرح «TelFlow Enterprise» (۱۳ صفحهٔ HTML در
  `Desktop\stitch_telepulse_automation_studio`) را داد و بعد اسکرین‌شات یک اپ دسکتاپ
  مشابه با این جمله که «اپ من باید این شکلی باشد». طبق همین، هر دو سطح ظاهری
  هم‌راستا شدند: کنسول وب (HTML محلی) و پنجرهٔ Studio (PySide6).
- **کنسول وب (`mpp/dashboard_ui.py`):** تم تیرهٔ قبلی جایش را به تم روشن سفید/آبی داد:
  بوم `#F8FAFC`، سایدبار تیرهٔ `#0F172A` با آیتم‌های حاشیه‌دار، نوار بالای سفید با
  جستجوی سراسری (`Ctrl+K` فقط ردیف‌های جدول صفحهٔ فعال را فیلتر می‌کند)، ردیف KPI
  حالت‌های صف، و ۱۳ گروه منو که هر ۲۲ پنل قبلی را پوشش می‌دهند — هیچ عملیات یا دکمه‌ای
  حذف نشد. کل CSS درون‌خطی است و هیچ چیزی از اینترنت بارگذاری نمی‌شود، پس آفلاین هم
  کامل است (Tailwind CDN فقط در فایل‌های مرجع طرح بود، نه در محصول).
- **Studio (`mpp/studio/`):** پالت به آبی `#2563EB` و بوم `#F1F5F9` تغییر کرد؛ هر آیتم
  سایدبار یک کارت حاشیه‌دار با آیکون در انتهای ردیف شد (`widgets.NavButton`)، کاشی
  آیکون کارت‌های آماری توپُر با گلیف سفید شد، نمودار میله‌ای دیگر میلهٔ چندصدپیکسلی
  نمی‌کشد، و نام برندِ بلند در سایدبار می‌شکند نه اینکه بریده شود. نوار عنوان پنجره با
  `DwmSetWindowAttribute` همان سرمه‌ای سایدبار شد؛ چون بومی ماند، جابه‌جایی/چسبیدن/
  بزرگ‌نمایی ویندوز دست‌نخورده است (روی ویندوزی که این صفت‌ها را ندارد، فقط بی‌اثر است).
- **چرا WebView نشد:** پوستهٔ دسکتاپ با `QtWebEngine` نیازمند `PySide6-Addons` بود و
  دسترسی به PyPI از این ماشین برقرار نبود؛ بنابراین ظاهر مرجع با همان PySide6 موجود
  بازسازی شد (ADR-009).
- **تست:** `pytest tests/test_studio_ui.py tests/test_studio_launcher.py
  tests/test_dashboard_ui_18_panels.py` → **45 passed in 7.61s** (exit 0)؛
  `ruff check mpp tests scripts` سبز. بررسی چشمی با رندر بدون‌نمایش
  (`WA_DontShowOnScreen`) به PNG انجام شد — صفحهٔ واقعی روی مانیتور مالک دیده نشد.
- **تست به‌روزشده:** `test_html_references_every_design_asset_and_has_responsive_dark_shell`
  به `..._responsive_light_shell` تغییر کرد و توکن‌های تم تیرهٔ قبلی را با توکن‌های تم
  روشن جدید می‌سنجد؛ هیچ بررسی دیگری حذف نشد.

### Changed — «امتحان یار» ریالی، کارت کپی‌شدنی، APK با نام خانوادگی و موتور روان‌تر

- **مبالغ ریالی:** همان چهار پلهٔ ۲۵۰/۵۰۰/۷۵۰/۱۰۰۰ هزار تومان، ولی از این پس به ریال
  نمایش و ثبت می‌شوند (۲٬۵۰۰٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰ ریال)؛ پیش‌نویس رسید، عنوان صندوق و
  کپشن رسید هم ریالی شدند. مالک گفت «مبلغ به ریال باشد»، پس واحد پول عوض شد نه پله‌ها.
- **شمارهٔ کارت:** عدد گروه‌بندی‌شده در متن راست‌چین گروه‌هایش برعکس دیده می‌شد (`0277
  8046 3373 6104`). حالا رقم‌های پیوسته داخل `<code>` می‌آیند (تپ = کپی در همهٔ
  کلاینت‌ها) و یک دکمهٔ «📋 کپی شمارهٔ کارت» با `copy_text` هم اضافه شد؛ صفحه با
  `parse_mode=HTML` می‌رود و اگر Bot API دکمهٔ کپی را نپذیرد، همان متن بدون آن دکمه
  دوباره فرستاده می‌شود تا کارت هرگز گم نشود. در `plan_pay_view` زیرربات‌ها هم شماره
  با LRI/PDI محصور شد تا در متن ساده درست دیده شود.
- **APK:** سه پرسش کوتاه شد: نام → نام خانوادگی → مقطع تحصیلی؛ هر سه در صندوق
  (`hub_messages`, نوع `exam_apk`) و در اعلان مالک می‌آیند.
- **کندی ربات:** موتور تا پیش از این هر ۳ ثانیه یک‌بار صف را می‌کشید و `sync`
  (ثبت وب‌هوک همهٔ ربات‌ها) را در همان حلقه و هم‌زمان با claim انجام می‌داد؛ هر تپ
  دست‌کم ۱٫۵ تا ۳ ثانیه انتظار داشت. حالا `claim_interval_seconds` پیش‌فرض ۱ است،
  تا وقتی صف کار می‌دهد بدون خواب دوباره claim می‌شود، و `sync` در یک نخ پس‌زمینه
  اجرا می‌شود. `config/settings.example.toml` و `settings.toml` نصب‌شده هم روی ۱
  تنظیم شدند.
- **تست:** `pytest tests/test_hub_brand.py tests/test_hub.py tests/test_hybrid_engine.py
  tests/test_hybrid.py -q` → ۶۳ passed؛ `ruff check mpp tests` سبز.
- تأیید در چت واقعی تلگرام (کپی کارت، مسیر APK، سرعت تپ) انجام نشده است؛ لینک
  `exam_url` هم هنوز ثبت نشده و منتظر آدرس مالک است.

### Added — خرید اشتراک و دانلود APK در بخش «امتحان یار»

- صفحهٔ `hub:exam` حالا دو دکمه دارد: «🛒 خرید اشتراک» و «📱 دانلود APK».
- **خرید:** چهار مبلغ ۲۵۰٬۰۰۰ / ۵۰۰٬۰۰۰ / ۷۵۰٬۰۰۰ / ۱٬۰۰۰٬۰۰۰ تومان؛ انتخاب هر مبلغ
  صفحهٔ شمارهٔ کارت و صاحب حساب را از تنظیمات پرداخت موجود (`app.payments.settings()`)
  نشان می‌دهد و پیش‌نویس `exam:receipt` با همان مبلغ ثبت می‌شود تا تصویر بعدی همان کاربر
  رسید همان مبلغ باشد. رسید با `sendPhoto` برای همهٔ `admin_ids` می‌رود و هم‌زمان در
  صندوق (`hub_messages`, نوع `exam_receipt`, `contact_value=file_id`) ثبت می‌شود.
- **APK:** نام و نام خانوادگی → مقطع تحصیلی → ثبت درخواست در صندوق (نوع `exam_apk`)
  و اعلان مالک با نام/مقطع/آیدی؛ به کاربر گفته می‌شود همان‌جا منتظر فایل بماند.
- مقصد اختیاری (`exam_url`) و متن معرفی قبلی دست‌نخورده ماندند.
- **تست:** `pytest tests/test_hub_brand.py -q` → ۲۳ passed (سه تست تازه: چهار مبلغ +
  شمارهٔ کارت و پیش‌نویس رسید، مسیر نام/مقطع و اعلان مالک، و رسیدن تصویر رسید به مالک)؛
  `ruff check` سبز. بیلد دوباره و نصب/ری‌استارت انجام شد (Studio PID 15436).
- تأیید در چت واقعی تلگرام انجام نشده است.

### Fixed — منوی ربات مدیر در لبهٔ ابری گم می‌شد

- گزارش مالک (۱۷:۳۷): «`/start` فقط سلام می‌دهد و منو بالا نمی‌آید». ریشه در
  `cloud/src/light.js` بود: لبه هر `/start` را با `config.welcome || "سلام!"` و
  `mainKeyboard(config)` جواب می‌داد؛ کانفیگ برند ربات مدیر در D1 خالی است
  (`welcome=""`، `buttons=0`) پس پیام «سلام!» بدون هیچ کیبوردی می‌رفت و منوی
  هاب (که در `data/mpp.db` ویندوز ساخته می‌شود) هرگز نمی‌رسید.
- رفع: لبه فقط برای رباتی که منوی برند ذخیره‌شده دارد `/start` را جواب می‌دهد؛
  در غیر این صورت آپدیت به موتور صف می‌شود و `HubUI.start` متن خوشامد و منوی
  واقعی را می‌فرستد (همان مسیری که `/panel` از قبل داشت).
- **تست:** `npm test` در `cloud/` → ۱۲/۱۲ passed، شامل تست تازهٔ «manager bot
  /start reaches the engine instead of a bare greeting» (بدون هیچ ارسال «سلام»
  از لبه و با یک Job `bot_update` برای account 2).
- انتشار: Worker نسخهٔ `35a9cd00-9101-47cb-b319-116c866edf50` روی
  `https://mpp-hybrid.alinaziri1381.workers.dev`.
- تأیید نهایی («منو در چت مالک دیده شد») انجام نشده و باید با `/start` مالک ثبت شود.

### Ops — پاک‌سازی صف با بکاپ و روشن‌شدن دوبارهٔ ارسال

- با دستور مالک: **بکاپ رمزنگاری‌شده** پیش از تغییر (`mpp backup --kind pre-queue-clean`)
  ساخته شد: `data/backups/mpp-20261207-101547-pre-queue-clean.enc` (۵٫۳MB، sha256 در خروجی دستور).
- در یک تراکنش، ۲۵ تحویل از پست‌های قبل از ۵ دسامبر و ۴۴ تحویل مقصد `mock`
  (۱۰ مورد هم‌پوشان) جمعاً **۵۹ تحویل** به وضعیت قابل‌بازگشت `stopped` رفتند
  (`STALE_CONTENT` / `MOCK_DESTINATION`)، Jobهایشان هم مطابق قاعدهٔ `_finalize_job`
  نهایی شدند. `pending` از ۳۹۷۹ به ۳۹۲۸ رسید.
- سپس `mpp resume` اجرا شد؛ `forwarding_paused=false`، `first_run_armed=true` و
  scheduler دوباره claim می‌کند (لاگ: pacing ۳۰s و تحویل ۱۳۲۱ به بعد).
- **تست واقعی ربات:** آپدیت ساختگی `/panel` با توکن/سکرت واقعی ربات از مسیر
  `/tg/<bot_key>/webhook` به Worker فرستاده شد (`http=200`)، و موتور آن را در
  `processed_cloud_jobs` با `state=done` و `result={"account_id": 2, "route": "admin"}`
  ثبت کرد — یعنی دستورهای ربات مدیر حالا به پنل می‌رسند.
- **مانع باقی‌مانده:** هر تحویل با `PERMISSION_DENIED` به `needs_manager_review` می‌رود؛
  `check-access` برای حساب‌های ۲ و ۳ روی یک مقصد نمونه `unknown` است و همهٔ ۱۴۲ مقصد
  `unverified` — ربات در گروه‌های مقصد ادمین نیست (K-061).

### Fixed — دستورهای ربات مدیر از مسیر ابری بی‌پاسخ می‌ماندند

- مالک گزارش داد `/panel`، `/menu`، `/review` و `/setup` در ربات مدیر پاسخ نمی‌دهند.
  لاگ موتور دلیل را نشان داد: Jobهای `bot_update` با `mpp.sub_bots.SubBotError: ربات
  زیرمجموعه پیدا نشد` شکست می‌خوردند، چون Cloud آپدیت هر ربات را (شامل ربات مدیر،
  account 2) به همان مسیر زیرربات‌ها می‌فرستد و account 2 در `sub_bot_configs` نیست.
- `mpp/hybrid/jobs.py` حالا اگر `account_id` برابر `telegram.admin_bot_account_id`
  باشد، آپدیت را به `bot_poller.handle_webhook_update` (پنل مدیریت) می‌دهد؛ مسیر
  `_admin_update` هم از همان تابع مشترک استفاده می‌کند.
- **تست واقعی:** `pytest tests/test_hybrid.py -q` → **۸ passed** (تست تازهٔ
  `test_a_manager_bot_update_goes_to_the_admin_panel`)؛ `ruff check` سبز.
- بیلد/نصب مجدد Studio (۱۳:۴۱) و وب‌هوک هر ۶ ربات دوباره ثبت شد؛ تأیید پاسخ
  واقعی `/panel` منتظر تپ بعدی مالک است.

### Added — انتخاب و اتصال هر پروفایل تونل از صفحهٔ «شبکه و تونل»

- جدول پروفایل‌ها در Studio یک ستون «اقدام» گرفت و هر ردیف دکمهٔ «انتخاب و اتصال»
  دارد: `tunnel_profiles.select_active(id)` و سپس `connect_active()` در یک اکشن پس‌زمینه
  (`mpp/studio/pages.py`). پیش از این، انتخاب پروفایل فقط با `mpp tunnels select`
  ممکن بود و دکمهٔ کلی «اتصال تونل» همیشه پروفایل فعال قبلی را وصل می‌کرد.
- پورت‌های محلی نصب مالک از `10808/10809` به `11000/11001` رفت تا با کلاینت xray
  خودش (PID 17800 روی 10808) تعارض نداشته باشد؛ `[telegram] proxy_url` روی همان
  کلاینت سالم `socks5h://127.0.0.1:10808` ماند و `autostart=false` است.
- **باگ رفع‌شده:** `TelegramBotAdapter.wire_ready()` پورت `[proxy]` را probe می‌کرد
  حتی وقتی `[telegram] proxy_url` صریح بود؛ پس با پورت‌های جدا، fail-closed همهٔ
  فراخوانی‌ها را رد می‌کرد و لاگ می‌گفت «required local tunnel listener is not
  reachable» در حالی که Bot API از 10808 سالم بود. حالا میزبان/پورت از همان URL
  مؤثر خوانده می‌شود (`mpp/platforms/telegram_bot.py`).
- **تست واقعی:** `pytest tests/test_tunnel_proxy.py -q` → **۲۰ passed** (تست تازهٔ
  `test_the_readiness_probe_follows_an_explicit_proxy_url`)؛ `ruff check` سبز.
- **شاهد اجرا:** پس از بیلد/نصب (۱۳:۳۴)، لاگ موتور برای هر شش ربات «answers through
  the cloud webhook» نوشت، `engine.state=online` با age ۱s، و `netstat` کلاینت مالک
  (PID 17800) را روی 10808 و هستهٔ خود اپ را روی 11000/11001 نشان داد.
- آنچه تأیید نشد: کلیک واقعی روی دکمهٔ ردیف (پنجره دیده نشد) و عبور ترافیک از
  پروفایل‌های ذخیره‌شده (K-058: `curl` از 11000 هنوز `000` می‌دهد).

### Build — بازگرداندن نسخهٔ UI (MPP Studio) به نصب مالک

- مالک نسخهٔ CLI/بیلد تازه را «نسخهٔ قدیمی» خواند و Studio (پنجرهٔ PySide6) را خواست؛
  Studio در مخزن بود ولی بیلد/نصب نشده بود، پس `packaging/studio.spec` با
  `mpp.hybrid*` و `mpp.admin.desktop` تکمیل شد تا موتور ۲۴ساعته داخل همان اپ بالا بیاید.
- بیلد اول با `SubprocessDiedError` روی `hook-pygments` (`collect_submodules('pygments.lexers')`،
  کد خروج `0xC0000409`) شکست خورد؛ هیچ کد پروژه pygments را import نمی‌کند، پس
  `pygments` در `EXCLUDES` قرار گرفت و بیلد دوباره اجرا شد.
- **شاهد بیلد:** `python -m PyInstaller --noconfirm --clean packaging/studio.spec` →
  `INFO: Build complete!` و `dist/MPP-Studio/MPP-Studio.exe` (۱۱٫۸MB، ۱۳:۰۶).
- **شاهد نصب:** کپی merge روی `%LOCALAPPDATA%\MultiPlatformPublisher` (۹ فایل/پوشهٔ ریشه
  به‌روز شد، `config/`/`data/`/`.env`/`logs/` حفظ شد)؛ `mpp.exe` نسخهٔ ۳٫۰٫۰ و Studio
  هر دو در همان پوشه.
- **شاهد اجرا:** `MPP-Studio.exe` (PID 16076) بالا آمد، `logs/studio-startup-error.log`
  ساخته نشد و در `mpp.log` نوشت «sub-bot supervisor (re)started 5 bot(s)» — یعنی قفل
  `Global\MultiPlatformPublisher` را گرفته و موتور را خودش اجرا می‌کند.
- **شاهد Heartbeat:** `mpp cloud status` → `engine.state=online`، `age_seconds=22`،
  `internet=online`، `telegram=ok`، صف ابری `done=56/failed=6`.
- آنچه تأیید نشد: دیدن پنجره با چشم، اجرای Job سنگین با کامپیوتر خاموش، و ارسال
  واقعی صف محلی (۳۸۸۴ مورد pending) — تونل محلی هنوز به Bot API نمی‌رسد (K-052).

### Fixed — Studio ارسال واقعی را قفل می‌کرد و پروکسی با کلاینت مالک تداخل داشت

- **ارسال صفر:** `packaging/studio.py` موتور را با `App(config)` می‌ساخت، پس
  `live_confirmed` همیشه `False` بود و لاگ می‌گفت «live sending is not confirmed …
  zero sends are allowed». پنل Tk همین حالت را از تصمیم پایدار مالک می‌خواند
  (`desktop.py`: `live_confirmed = state.is_first_run_armed()`). استودیو هم همان
  قاعده را گرفت؛ دیتابیس نصب‌شده `first_run_armed=true`، `global_stop=false` بود.
- **علت واقعی تونل:** لاگ `tunnel.log` نشان داد xray خود اپ روی `10808` بالا نمی‌آمد:
  `bind: Only one usage of each socket address` — کلاینت xray خود مالک (PID 17800)
  همان پورت را داشت. پس به‌جای بالا آوردن هستهٔ دوم، اپ به همان کلاینت وصل شد:
  `[proxy] socks_port=10808`، `http_port=10809`، `autostart=false` (بکاپ
  `config/settings.toml.bak-20261207`).
- **شاهد واقعی:** `curl --socks5-hostname 127.0.0.1:10808 https://api.telegram.org`
  → **302 در ۱٫۸۷s**؛ لاگ موتور برای هر شش ربات: «bot #N answers through the cloud
  webhook»؛ `delivery 1313/1314` حالا به تلگرام می‌رسند و `PERMISSION_DENIED`
  می‌گیرند (ربات در کانال مقصد ادمین نیست) و به `needs_manager_review` می‌روند؛
  `pending` صف محلی از ۳۸۸۴ به ۳۸۸۲ کاهش یافت و `engine.state=online` با age ۱۹s.

## [Unreleased] — ۲۰۲۶-۱۲-۰۶

### Docs — معماری هدف نسل بعد (MISSION 02، بدون کد)

- ۱۶ سند طراحی در `docs/architecture/` نوشته شد (TARGET_ARCHITECTURE، SYSTEM_COMPONENTS،
  DIRECTORY_STRUCTURE، CLOUD_DESKTOP_COMMUNICATION، 24_7_AVAILABILITY_DESIGN،
  TELEGRAM_ADAPTER_ARCHITECTURE، DATABASE_TARGET_SCHEMA، MULTI_TENANT_DESIGN،
  COOPERATION_ENGINE_DESIGN، DESKTOP_UI_BLUEPRINT، SECURITY_ARCHITECTURE،
  RELIABILITY_AND_RECOVERY، TESTING_STRATEGY، MIGRATION_STRATEGY،
  IMPLEMENTATION_ROADMAP، ARCHITECTURE_DECISIONS با ADR-101..115 و OPEN-1..8).
- دلیل: مالک جداسازی «دسترس‌پذیری ربات» از «تحویل پیام» را می‌خواهد تا ادعای ۲۴/۷
  کاذب ساخته نشود؛ اسناد قبلی (`hybrid-always-on.md`، `system-overview.md`) هم با
  وضعیت واقعی (Worker منتشرشده در `a959036` و `engine_state=offline`) متناقض بودند.
- تناقض‌ها در بخش ۹ `TARGET_ARCHITECTURE.md` ثبت شد. هیچ کد، پیکربندی، مهاجرت یا
  دیتابیس تغییر نکرد؛ هیچ اجرایی از MISSION 03 آغاز نشده است.

### Fixed — انتظار تست‌های پروکسی با `socks5h`

- تغییر عمدی `mpp/config.py` که پروکسی SOCKS را به `socks5h://` می‌برد (DNS سمت تونل،
  نه resolver محلیِ آلوده) سه تست را قرمز کرده بود: تست‌ها هنوز `socks5://` را
  انتظار داشتند. دلیل: رفتار درست عوض شده بود، نه کد؛ پس فقط انتظار تست اصلاح شد.
- `tests/test_ai_proxy.py` و `tests/test_tunnel_proxy.py` حالا `socks5h://` را
  assert می‌کنند. تست‌های ورودی/دیالر که خودشان `socks5://` می‌سازند دست‌نخورده‌اند
  (آن‌ها قرارداد ورودی کاربر را می‌سنجند، نه خروجی خودکار).
- **تست واقعی:** `pytest tests/test_ai_proxy.py tests/test_tunnel_proxy.py -q` →
  **۲۹ passed**؛ هر سه تست نام‌برده جداگانه هم سبز؛ `ruff check .` → All checks passed.

### Added — ماژول «همکاری با ما» (Cooperation)

- **داوطلب بدون خرید اشتراک** از دکمهٔ «🤝 همکاری با ما» در **همهٔ** ربات‌ها (ربات مدیر
  و هر ربات زیرمجموعه) وارد جریان می‌شود و **یک** لینک گروه می‌گیرد؛ همان پیام می‌گوید
  کدام دو ربات مجموعه (ربات‌هایی که در آن گروه تأیید نشده‌اند) را باید اضافه کند.
  دلیل: تلگرام اجازه نمی‌دهد رباتی ربات دیگری را اضافه کند؛ کار باید با اکانت انسانی
  و دسترسی ادمین انجام شود، پس سیستم فقط راهنمایی، توزیع و **تأیید واقعی** را انجام می‌دهد.
- **`mpp/cooperation/`**: جدول‌های مستقل `coop_groups`, `coop_helpers`, `coop_bots`,
  `coop_group_bots`, `coop_tasks`, `coop_events` (مهاجرت ۲۹). حضور هر ربات در هر گروه
  جداگانه ثبت می‌شود؛ رباتی که بعداً اضافه شود، گروه‌های «تکمیل‌شده» را دوباره به صف
  برمی‌گرداند تا همهٔ ربات‌های فعال در همهٔ گروه‌ها باشند.
- **توزیع امن و بدون تکرار:** انتخاب تصادفی گروه آزاد + ایندکس یکتای جزئی
  `uq_coop_open_task_group` روی وظیفه‌های باز؛ درخواست هم‌زمان دو داوطلب یک گروه را
  دو بار نمی‌گیرد (تست شش‌رشته‌ای). «یک گروه هم‌زمان به دو نفر» در سطح دیتابیس رد می‌شود.
- **دکمهٔ «⏭ وظیفهٔ بعدی»** برای وقتی که داوطلب نمی‌تواند ربات را اضافه کند: وظیفه
  بسته و گروه آزاد می‌شود (و بلافاصله به همان شخص داده نمی‌شود). مهلت هر وظیفه
  قابل تنظیم است و `release_expired()` وظیفه‌های معوق را آزاد می‌کند.
- **تأیید واقعی با Bot API:** `BotMembershipVerifier` با توکن خودِ هر ربات
  `getChatMember` می‌زند؛ فقط پاسخ «عضو/ادمین» وظیفه را می‌بندد. پاسخ نامشخص یا
  نبود توکن → `needs_review` و تصمیم مدیر (تأیید/رد دستی). هیچ توکنی در جدول، لاگ
  یا پیام ذخیره/نمایش داده نمی‌شود.
- **پنل دسکتاپ «همکاری با ما»:** آمار (کل/تکمیل/باقی‌مانده/در حال انجام/ناموفق/
  همکاران فعال)، تنظیم اندازهٔ بسته و تعداد ربات هر وظیفه و مهلت، افزودن تکی و
  گروهی لینک، جست‌وجو و فیلتر وضعیت، ویرایش/فعال‌سازی/بازگرداندن/حذف گروه، تأیید و
  رد وظیفه، و مدیریت فعال/غیرفعال ربات‌ها. همهٔ این کارها در `audit_logs` و
  `coop_events` ثبت می‌شوند.
- **مهاجرت ۲۹ فقط افزودنی است**؛ فهرست موجود `helper_pool` (۱۵۴ گروه در دیتابیس مالک)
  در اولین اجرا به `coop_groups` منتقل می‌شود. بررسی روی **کپی** دیتابیس واقعی:
  نسخه به ۳۰ رسید، شش جدول و ایندکس ساخته شد، ۱۵۴ گروه وارد شد، هیچ سطری حذف نشد.

### Tests — ماژول همکاری

- `pytest tests/test_cooperation_module.py` → **۲۰ passed** (`exit 0`) — شامل تخصیص
  هم‌زمان ۶ داوطلب روی ۳ گروه (هیچ گروهی دو بار تحویل نشد)، تأیید موفق/ناموفق،
  «وظیفهٔ بعدی»، آزادسازی پس از مهلت، ربات تازه و گزارش‌ها.
- `pytest tests/test_admin_bot.py -k "help or helper or promo"` و
  `tests/test_sub_bot_helpers.py` → سبز؛ `tests/test_desktop_ui.py`,
  `tests/test_all_34_features.py`, `tests/test_app_e2e.py`, `tests/test_control_panel.py`
  → **۴۸ passed**.
- `ruff check .` → **All checks passed**.
- `python scripts/security/scan_secrets.py --worktree` → **clean (work tree)**.

### Added — معماری Hybrid: لایهٔ ابری همیشه‌آنلاین + موتور ویندوز

- **`cloud/`**: Worker مستقل با D1، Queues (+DLQ)، یک Durable Object و Cron پنج‌دقیقه‌ای.
  وب‌هوک هر ربات را با `secret_token` می‌پذیرد و بی‌درنگ ۲۰۰ می‌دهد؛ سپس در `waitUntil`
  یا پاسخ سبک می‌دهد یا Job پایدار می‌سازد. دلیل: با خاموش بودن PC نباید آپدیت گم
  شود و تلگرام نباید retry/disable کند.
- **`mpp/hybrid/`**: موتور ویندوز. `heartbeat`، `sync` (آینهٔ ربات/پلن/کارت/مشتری)،
  `claim`، اجرا و `result`؛ همه با امضای HMAC و مقایسهٔ ثابت‌زمان. Job از نوع
  `bot_update` همان `handle_update` موجود را صدا می‌زند، پس خرید/رسید/منوها دوباره
  پیاده نشدند. `channel_post` mêmes به collector موجود می‌رود؛ `admin_update` به
  `BotUpdatePoller.handle_webhook_update` (تازه).
- **عدم تکرار:** جدول محلی `processed_cloud_jobs` (مهاجرت ۳۰) + `lease_until` در D1.
  Job با `done`/`unknown_result` فقط دوباره گزارش می‌شود؛ Job نیمه‌تمام غیرتکرارپدیر
  `unknown_result` می‌شود (ADR-007).
- **پنل «زیرساخت ۲۴/۷»** در دسکتاپ و دستورهای `mpp cloud status|sync|webhooks|check`.
- ربات‌های تحت وب‌هوک به‌طور خودکار از long polling کنار می‌روند (وگرنه ۴۰۹ و
  حذف وب‌هوک)؛ `mpp cloud webhooks --delete` بازگشت کامل است.
- همگام‌سازی مشتریان با digest تا بودجهٔ نوشتن D1 پلن رایگان نسوزد (K-048).
- **تست:** `node --test cloud/test/*.test.mjs` → **۱۰ passed** (D1 واقعی روی
  `node:sqlite`، Bot API جعلی). `pytest tests/test_hybrid.py tests/test_hybrid_engine.py`
  → **۱۲ passed**. `ruff check mpp tests` سبز.

### Deployed — ۲۰۲۶-۱۲-۰۶

- **Worker روی حساب مالک منتشر شد:** `https://mpp-hybrid.alinaziri1381.workers.dev`؛
  D1 `mpp-hybrid` (region EEUR)، صف‌های `mpp-jobs`/`mpp-jobs-dlq`، Cron `*/5`،
  Secretهای `ENGINE_SHARED_SECRET`/`TOKEN_KEY`/`ADMIN_TOKEN`. `/health` → `ok`.
- **`POST /api/webhooks` (فقط مالک):** ثبت/حذف وب‌هوک همهٔ ربات‌ها با توکن رمز‌شده
  از سمت Cloudflare، برای وقتی تونل محلی یا کامپیوتر در دسترس نیست.
  دستور: `mpp cloud webhooks --remote [--delete]`. تست Node: ۱۱ passed.
- **رفع مسیر Bot API پشت DNS فیلترشده:** `telegram.proxy_url` حالا `socks5h://`
  می‌سازد تا نام میزبان در تونل حل شود (قبلاً DNS محلی، `api.telegram.org` را
  به ۱۰.۱۰.۳۴.۳۵ می‌داد و TLS با EOF می‌شکست). `CloudClient` هم User-Agent
  صریح می‌فرستد (Cloudflare به UA پیش‌فرض پایتون ۴۰۳/۱۰۱۰ می‌داد).
- **خطای ارسال دیگر پنهان نمی‌شود:** اگر `sendMessage` رد شود، متن خطا در `bots.last_error`
  ثبت می‌شود (قبلاً آپدیت ۲۰۰ می‌گرفت و خطا گم می‌شد)؛ `/api/infra` هم ۱۵ رویداد آخر
  `bot_events` را برمی‌گرداند تا معلوم شود هر آپدیت «answered» یا «enqueued» شده است.
- **نتیجهٔ واقعی:** برای ۶ ربات وب‌هوک ثبت شد و تلگرام آپدیت‌ها را به Worker رساند
  (`last_update_id` پر شد؛ backlog صف ۳۷). اجرای Job با موتور هنوز آزموده نشده (T-017).

## [Unreleased] — ۲۰۲۶-۱۲-۰۵

### Added — خرید درون هر ربات، رسید برای مالک، تایید از همان ربات

- **مشتری برای خرید لازم نیست به `@Alinazirii` پیام بدهد.** هر پلن در صفحهٔ تعرفه‌ها
  یک دکمهٔ `sb:buy:<کد پلن>` شد؛ با زدنش شمارهٔ کارت، صاحب حساب، مبلغ و ظرفیت/مدت
  از تنظیمات واقعی خوانده می‌شود و همان چت «منتظر رسید» علامت می‌خورد. دلیل: تا پیش
  از این، همهٔ ربات‌ها فقط لینک پشتیبانی می‌دادند و فروش بیرون از ربات انجام می‌شد.
- عکس بعدی همان چت **خصوصی** (عکس گروه هرگز رسید حساب نمی‌شود) به‌عنوان رسید در
  `payment_receipts` با وضعیت `pending` ثبت و به‌صورت کارت همراه دکمه‌های «✅ تایید»
  و «❌ رد» به مالک فرستاده می‌شود (`AdminBot.send_receipt_card`، با نسخهٔ متنی اگر
  تلگرام عکس را رد کند). رسید تکراری تا تعیین وضعیت رسید قبلی رد می‌شود.
- ستون `source_account_id` (مهاجرت ۲۴) و `SubBotService.send_to` کاری می‌کنند که
  پیام تایید/رد از **همان رباتی** برود که مشتری در آن خرید کرده؛ اگر آن ربات پیام
  ندهد، ربات مدیر جایگزین است. دلیل: مشتری ربات زیرمجموعه ممکن است هرگز ربات مدیر
  را باز نکرده باشد.
- **تست:** `ruff check mpp tests scripts` سبز؛ `pytest tests/test_subbot_purchase.py
  tests/test_payment_flow.py tests/test_sub_bots.py` → **48 passed** (`exit 0`).
  در تلگرام واقعی دیده نشده؛ نیاز به بیلد تازهٔ اپ → K-045 و T-050.

### Added — مرکز برند شخصی (هاب)

- **`/start` اکنون هاب برند را باز می‌کند، نه قیف اشتراک را.** دلیل: صفحهٔ اول باید
  هویت مالک (رزومه، نمونه‌کار، محصولات، سفارش پروژه) باشد؛ پنل فوروارد یک مقصد
  *داخل* این منو است، پس هیچ کاربری با `/start` وارد انبوردینگ نمی‌شود. تصمیمِ
  «چه کسی پنل دارد» با `PaymentService.find_customer` فقط خوانده می‌شود تا بازکردن
  `/start` هیچ مشتری تازه‌ای نسازد.
- `mpp/hub/` (models, service, ui, takhfifan): جدول‌های مستقل هاب و صفحه‌های فارسی
  آن. مرز صریح است: هاب صف، مقصد، اعتبار و جریان ارسال را صدا نمی‌زند و موتور
  فوروارد هم هیچ صفحهٔ برند را رندر نمی‌کند.
- مهاجرت‌های `25` تا `28` (`SCHEMA_VERSION = 28`) فقط افزودنی‌اند و با `checkfirst`
  اجرا می‌شوند؛ هیچ سطر یا ستونی بازنویسی نمی‌شود.
- `docs/HUB_BRAND_BOT_FA.md` و `scripts/verify_hub_migration.py` برای مستندسازی و
  بررسی مهاجرت.
- فید تخفیفان با شمارندهٔ مستقل و کلید اعلان جدا برای هر کاربر.

### Fixed — تونل

- **نصب یک‌کلیکی هستهٔ تونل هیچ‌وقت موفق نمی‌شد (K-047).** `os.replace` یک rename
  است و ویندوز rename بین درایوها را نمی‌پذیرد؛ دانلود در `%TEMP%` روی C: است و
  پروژه روی E:، پس نصب با `WinError 17` برمی‌گشت و ربات بدون تونل می‌ماند. حالا در
  صورت شکست rename، فایل با `shutil.copy2` کپی می‌شود. تست:
  `tests/test_core_install.py` → **5 passed**؛ نصب واقعی: Xray 26.11.9 در
  `tools/xray/xray.exe` و `getMe @alinaziribot` پشت همان تونل موفق شد.
- **xhttp route از دست می‌رفت.** `path`/`host`/`mode`/`extra` یک لینک xhttp نادیده
  گرفته می‌شد، پس هستهٔ Xray با مسیر خالی وصل می‌شد، سرور Session را می‌بست و اپ
  فقط می‌توانست بگوید «تونل در دسترس نیست». اکنون تنظیمات هر ترانسپورت از خود لینک
  ساخته می‌شود و `ss` هم برچسب `#name` را داخل endpoint نگه نمی‌دارد.
- **K-035 بسته شد:** نقل‌قول داخلی f-string در `tests/test_tunnel_stream_settings.py`
  به متغیر میانی منتقل شد، چون روی Python 3.11/3.12 سینتکس نامعتبر است و
  `ruff check .` را قرمز می‌کرد.

### Changed — تست

- `tests/conftest.py` پنجرهٔ Tk تست‌های دسکتاپ را فوراً `withdraw` می‌کند تا هر اجرای
  تست پنجره روی صفحهٔ مالک باز نکند.
- تست‌های قیف اشتراک (`test_admin_bot`, `test_control_panel`, `test_identity_login_ux`,
  `test_payment_flow`) مسیر `/start` را مستقیم روی `control_panel.start` صدا می‌زنند،
  چون `/start` دیگر مال هاب است.

### Tests — نتیجهٔ واقعی این دور (۲۰۲۶-۱۲-۰۵)

- `pytest tests/test_tunnel_stream_settings.py tests/test_tunnel_xhttp.py` → **19 passed**، `exit 0`.
- `pytest tests/test_admin_bot.py -v` → **19 passed in 530.79s**، `exit 0`.
- `pytest tests/test_hub.py tests/test_hub_brand.py tests/test_control_panel.py tests/test_identity_login_ux.py tests/test_payment_flow.py` → **77 passed in 786.38s**، `exit 0`.
- `ruff check .` → **All checks passed**، `exit 0`.
- `scan_secrets.py --worktree / --staged / --history` → پاک؛ هر سه Commit با hook سبز.

### Tests — اجرای کامل سوم پس از رفع K-043/K-044 (۲۰۲۶-۱۲-۰۵)

- `pytest tests -v --tb=short -o addopts=""` — **847 passed in 225.33s، `exit 0`**.
  این اولین اجرای کاملی است که هم شکست دسکتاپ و هم crash بومی در آن رخ نداد؛
  ۲۲۵ ثانیه در برابر ۲۵۸ ثانیهٔ اجرای پیشین، چون تست‌های پرداخت دیگر منتظر شبکه نمی‌مانند.
- `pytest tests/test_payment_flow.py tests/test_desktop_obsidian.py -v` → **23 passed
  in 8.95s، `exit 0`** (شاهد مستقیم رفع K-043).
- `ruff check .` → **All checks passed، `exit 0`**.
- `pytest tests` (کل مجموعه) — **اجرای اول این دور: `exit 3`**. یک تست بستن پنجرهٔ دسکتاپ زیر بار
  کند شد (assert روی thread وضعیت) و سپس فرآیند با `Windows fatal exception: code 0x80000003`
  در thread باقی‌ماندهٔ `_status_loop` از بین رفت. علت: `close()` فقط ۲ ثانیه join می‌کند
  (K-044) و تست پرداخت در همان لحظه تماس واقعی شبکه می‌زند (K-043).
- `pytest tests -v --tb=line` — **اجرای دوم: 847 passed in 258.18s، `exit 0`**.
- `pytest tests --collect-only -q` — **847 tests collected in 0.35s**. عدد Badge README
  (`tests-847 passing`) از قبل همین بود، پس عدد تغییر نکرد؛ Badge فقط با نتیجهٔ اجرای
  دوم تأیید شد (هر ۸۴۷ تست پاس شدند).
- **تفکیک عدد و تأیید T-041:** شمارش در commit `d69c746` (پیش از هاب) با worktree
  جداگانه **782** بود؛ چهار فایل تازه `test_hub.py` (۲۷)، `test_hub_brand.py` (۱۹)،
  `test_tunnel_stream_settings.py` (۱۵) و `test_tunnel_xhttp.py` (۴) جمعاً **۶۵** تست
  اضافه کردند: `782 + 65 = 847`. Badge از commit `0d3952f` همین ۸۴۷ را داشت، چون عدد
  آن زمان با فایل‌های هنوز commit‌نشدهٔ هاب اندازه‌گیری شده بود (سند همان Commit هم
  ۸۴۷ می‌گفت در حالی که درخت commit‌شده ۷۸۲ داشت — منشأ ابهام). پس عدد واقعی و Badge
  یکی‌اند و تغییر عدد لازم نبود؛ **T-041 با این اندازه‌گیری بسته شد.**

### Fixed — پایداری مجموعهٔ تست (K-043 / K-044)

- **K-043 بسته شد: تست‌های پرداخت دیگر تماس واقعی تلگرام نمی‌زنند.** `_bot()` در
  `tests/test_payment_flow.py` حالا `bot.membership.check` را stub می‌کند (همان
  قراردادی که `tests/test_hub.py` و `tests/test_hub_brand.py` دارند). دلیل: توکن جعلی
  `"token"` هر تماس `getChatMember` را تا timeout بلوکه می‌کرد و اجرای کامل مجموعه را
  کند و وابسته به شبکه می‌ساخت؛ سیاست کانال در تست‌ها با `app.onboarding` بررسی
  می‌شود، پس دروازهٔ خودِ تلگرام پوشش تستی لازم ندارد. شاهد: فایل‌های
  `test_payment_flow.py` + `test_desktop_obsidian.py` با هم **23 passed in 8.95s**
  (قبلاً همین مسیر دقیقه‌ها طول می‌کشید).
- **K-044 بسته شد: `DesktopApp.close()` thread وضعیت را از دست نمی‌دهد.** یک snapshot
  می‌توانست تا ۵ ثانیه در busy-wait قفل نوشتن SQLite بماند، ولی تابع فقط ۲ ثانیه join
  می‌کرد؛ نتیجه: تست بستن پنجره زیر بار مجموعه شکست می‌خورد و thread باقی‌مانده باعث
  crash بومی `0x80000003` در اجرای کامل شد. اکنون بودجهٔ join مقدار نام‌دار
  `CLOSE_JOIN_SECONDS = 10.0` است (فقط در shutdown، نه در حلقهٔ UI)،
  `_status_loop` پیش از گذاشتن snapshot تازه پرچم توقف را می‌خواند، و اگر thread باز هم
  زنده بماند هشدار لاگ می‌شود به‌جای اینکه خطای نهایی شود.

### Security

- **لایهٔ امنیتی انتشار GitHub اضافه شد.** پیش از این هیچ اسکن خودکار Secret و هیچ سند
  مدیریت Secret در مخزن نبود؛ تنها `.gitignore` وجود داشت که فقط جلوی commit بعدی را
  می‌گیرد. اکنون اسکنر بدون‌وابستگی `scripts/security/scan_secrets.py` سه حالت
  (work tree / staged / history) دارد، در pre-commit hook و CI اجرا می‌شود و مقدار
  Secret را چاپ نمی‌کند.
- **`.gitignore` سخت‌گیرانه‌تر شد** و پوشه‌های `secrets/`, `credentials/`, `private/`,
  `private-config/`, `sessions/`, `runtime-data/`, `customer-data/`, `reports/`,
  `subscriptions/`, `nodes/` و الگوهای کلید/توکن/کانفیگ را پوشش می‌دهد.
  دلیل اهمیت `reports/`: در درخت کاری فایل‌های واقعی گزارش گروه‌ها و `chat_id` وجود داشت
  که نباید هرگز منتشر شود.
- **`.env.example`** یک هشدار امنیتی صریح گرفت؛ مقادیر عمداً خالی ماندند چون
  `mpp.config.load_env` مقدار خالی را «تنظیم‌نشده» می‌خواند و Placeholder غیرخالی مثل
  `YOUR_BOT_TOKEN` به‌عنوان اعتبارنامهٔ واقعی خوانده می‌شد.
- **`.gitleaks.toml`** با allowlist باریک (فقط مقادیر جعلی مستند تلگرام و Placeholderهای
  `sk-test`/`sk-fake`) اضافه شد؛ هیچ پوشه‌ای به‌طور کامل مستثنا نشد.
- **`SECURITY.md`** و **`docs/security/SECRET_MANAGEMENT.md`**: مرز مخزن عمومی، فهرست
  متغیرها فقط با نام و محل تنظیم، رویهٔ چرخش، و رویهٔ پاسخ به حادثه.

### Added — Permanent agent memory

- `AGENTS.md` در ریشه: پروتکل اجباری شروع/پایان کار برای هر Agent، مرجع حقیقت،
  وضعیت‌های مجاز قابلیت و چک‌لیست ۹ مرحله‌ای انتشار.
- `docs/project-memory/`: `PROJECT_CONTEXT`, `CURRENT_STATE`, `ARCHITECTURE_DECISIONS`,
  `APPROVED_REQUIREMENTS`, `PENDING_TASKS`, `KNOWN_ISSUES`, `CHANGELOG`.
- `docs/architecture/`: نمای کلی، Hybrid Always-On، زیرساخت Cloudflare، موتور اجرای
  ویندوز، صف و بازیابی، معماری امنیت.
- `docs/operations/`: استقرار، بکاپ و بازیابی، عیب‌یابی.
- `.gitattributes`: قواعد LF/CRLF، فایل‌های باینری و نشانه‌گذاری Linguist.

### Documentation — وضعیت واقعی ثبت‌شده

- **ADR-004 (Hybrid Always-On) به‌عنوان تصمیم تأییدشده ثبت شد، اما وضعیت پیاده‌سازی
  `PLANNED` است.** بررسی کد در این تاریخ هیچ Cloudflare/Worker/Wrangler، Heartbeat یا
  صف مشترک Cloud↔Windows نشان نداد. ثبت صادقانهٔ این تفاوت، هدف اصلی این تغییر است.

### Tests

- `python -m pytest tests -q` — نتیجهٔ اجرا در `CURRENT_STATE.md` ثبت شده است.
- `python scripts/security/scan_secrets.py --worktree` — تنها ۵ مورد، همه در فایل‌های تست
  و با مقادیر جعلی استاندارد تلگرام؛ پس از allowlist دقیق، پاک.
- `python scripts/security/scan_secrets.py --history` — ۲۷ commit، ۴۹۸ blob؛ هیچ
  `.env`، Session، کلید، دیتابیس یا بکاپی هرگز commit نشده بود.

### Not published (به دلیل ریسک امنیتی)

- `reports/*` (نام گروه‌های واقعی و `chat_id`)، `data/`, `logs/`, `backups/`, `archive/`,
  `_pre_fix_snapshot_*`, `build/`, `dist/`, بستهٔ ZIP نسخه.
- ماژول هاب و ۱۲ فایل تغییرکردهٔ کار در جریان مالک: **حفظ شد، منتشر نشد** (T-001, T-002).

---

<!--
## [3.0.0] — تاریخ
### Added / Changed / Fixed / Security
-->

## قالب افزودن ورودی

```markdown
## [Unreleased] — YYYY-MM-DD

### Added
- **چه چیزی.** چرا لازم بود و چه اثری دارد.

### Security
- ...

### Tests
- فرمان اجراشده — نتیجهٔ واقعی.
```
