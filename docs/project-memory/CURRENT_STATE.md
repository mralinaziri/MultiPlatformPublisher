# CURRENT_STATE — وضعیت فعلی توسعه

**تاریخ ثبت:** ۲۰۲۶-۱۲-۰۵ · **Branch:** `main` · **نسخهٔ پروژه:** `3.0.0`
**Repository:** `alinaziri1381/MultiPlatformPublisher`

> توجه: GitHub هنگام Push اعلام می‌کند مخزن به
> `mralinaziri/MultiPlatformPublisher` منتقل شده است. URL فعلی `origin` با
> redirect کار می‌کند؛ تغییر آن به تصمیم مالک است.

> این سند **حافظهٔ اصلی ایجنت** است. اگر با کد ناسازگار بود، کد مرجع است و این سند
> باید اصلاح شود (AGENTS.md بند ۱ گام ۶).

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
| **ماژول همکاری با ما** | `TESTED` | `mpp/cooperation/` (service/verifier/texts/models)، مهاجرت ۲۹، پنل `CooperationCenterPage`، `tests/test_cooperation_module.py` ۲۰ passed؛ در تلگرام واقعی اجرا نشده (K-051) |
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

- ❌ «لایهٔ Cloud پیاده شده است» — هیچ کد Cloudflare/Worker/Heartbeat در مخزن نیست.
- ❌ «هاب در محیط واقعی دیده شده است» — فقط تست خودکار سبز است؛ روی ربات واقعی اجرا نشده (`VERIFIED` نیست).
- ❌ «همهٔ تست‌ها در CI سبز است» — آخرین اجرای محلی ملاک است، نه ادعا.
- ❌ **«ربات ۲۴ ساعته / همیشه روشن است» — غلط است.** آنچه پیاده شده: (۱) پنجرهٔ انتشار
  پیش‌فرض باز است (`window_enabled=false`، یعنی بدون ساعت‌های خاموشی)؛ (۲) `mpp
  autostart enable` یک لانچر در Startup ویندوز می‌گذارد تا برنامه بعد از لاگین کاربر
  مخفی بالا بیاید. آنچه **نیست**: هیچ لایهٔ Cloud/Heartbeat/Supervisor وجود ندارد
  (ADR-004 → `PLANNED`)، پس با خواب/خاموشی کامپیوتر، قطع اینترنت، بستن اپ یا crash،
  ربات پیام نمی‌گیرد و خودکار برنمی‌گردد.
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
