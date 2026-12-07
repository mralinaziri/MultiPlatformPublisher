# SECURITY_AUDIT — ممیزی امنیت

**محدوده:** مدیریت Secret، احراز هویت/مجوز، انزوای مشتری، دسترسی DB، لاگ، ریسک
افشا در GitHub.
**قاعده:** هیچ مقدار Secret، شماره، توکن یا Session در این سند نیست — فقط نام، مسیر و مکانیزم.

---

## ۱. مدیریت Secret

| مورد | پیاده‌سازی | شاهد | ارزیابی |
|---|---|---|---|
| رمزنگاری اعتبارنامه | AES-256-GCM با AAD مخصوص هر account/platform | `mpp/security/crypto.py::CryptoBox` | خوب |
| محل نگهداری | `api_credentials.payload` (BLOB رمزنگاری‌شده) | `security/store.py` | خوب |
| کلید اصلی | `master.key` محافظت‌شده با DPAPI ویندوز | `security/dpapi.py`, `crypto.py::load_or_create` | خوب |
| جایگزین محیطی | `MPP_MASTER_KEY` | `crypto.py::_env_key` | ریسک: کلید در env فرایند |
| Fallback plaintext | فقط با `allow_plaintext_fallback=True` | `SecurityConfig.allow_plaintext_fallback=False` | امن به‌صورت پیش‌فرض |
| Escrow کلید | `security/key_escrow.py` برای بازیابی | همان | خوب (نیازمند رویه) |
| حذف توکن | `delete_bot_token`, `delete_platform_credential` | `store.py` | خوب |
| توزیع ابری توکن | AES-GCM با `TOKEN_KEY` در Worker | `cloud/src/crypto.js::encryptToken` | خوب در طراحی |

**نکته:** فایل `data/user.session` (Telethon) توسط خود کتابخانه ذخیره می‌شود و
**رمزنگاری برنامه را ندارد**. در `.gitignore` است (`*.session`) اما روی دیسک
plaintext است. این یک ریسک محلی پذیرفته‌شده است، نه نقص کد.

## ۲. احراز هویت و مجوز

| سطح | مکانیزم | شاهد | ارزیابی |
|---|---|---|---|
| ربات مدیر | `admin_ids` (env/config) + `bot_admins` (DB) | `AdminBot._allowed` | خوب؛ وابسته به هویت تلگرام |
| ادمین‌های اضافه | جدول `bot_admins` با `added_by` | `models.py` §319 | خوب |
| زیرربات/مشتری | شناسهٔ تلگرام → مشتری | `PaymentService.find_customer` | متوسط (بدون رمز دوم) |
| داشبورد وب | کوکی HttpOnly + `hmac.compare_digest` | `dashboard.py` ~۱۱۶۳ | خوب |
| نوشتن داشبورد | بررسی `Origin` هم‌مبدأ (CSRF) | `dashboard.py::_check_origin` | خوب |
| bind داشبورد | فقط `127.0.0.1` | `dashboard.py` | خوب |
| Worker ابری | HMAC + timestamp روی `/engine/*` | `cloud/src/crypto.js::verifyEngineRequest` | خوب |
| Admin API ابری | Bearer `ADMIN_TOKEN` | `verifyAdminRequest` | خوب |
| Webhook ابری | مسیر مخفی + secret توکن | `cloud/src/index.js` | متوسط (secret path ≠ رمز) |

## ۳. انزوای مشتری

- مرز داده در `Destination.customer_id` و `PublishRoute.customer_id` است؛
  `gate_sql` در claim تضمین می‌کند مشتری بلوکه‌شده ارسال نکند.
- هیچ HTTP API عمومی‌ای وجود ندارد که با پارامتر `customer_id` داده بدهد؛
  همهٔ دسترسی‌ها از ربات/دسکتاپ/CLI محلی است.
- عملیات مشتری در `CustomerService` با `_audit` ثبت می‌شود.
- **ریسک:** مدیر (مالک) به همهٔ داده‌ها دسترسی دارد؛ مرز «مشتری ↔ مشتری» است، نه
  «مشتری ↔ مالک». این طراحی است، نه باگ.

## ۴. دسترسی به دیتابیس

| مورد | وضعیت |
|---|---|
| فایل DB | `data/mpp.db`، **بدون رمزنگاری at-rest** |
| اطلاعات شخصی در DB | شمارهٔ تماس (`contacts.normalized_phone`)، نام/آدرس مشتری در `payment_receipts`/`customers` |
| دسترسی | هر فرایند محلی با دسترسی فایل میتوان خواند |
| بکاپ | رمزنگاری‌شده (`backup/manager.py`) |

یعنی امنیت داده در حال استراحت به **امنیت ویندوز/فایل‌سیستم** واگذار شده است.
برای دادهٔ مشتری واقعی، این باید در بازسازی با گزینهٔ SQLCipher یا حداقل
رمزنگاری دیسک (BitLocker) پوشش داده شود.

## ۵. لاگ و افشا

- `logging_setup.py::RedactionFilter` توکن/سشن/شماره/هش را ماسک می‌کند؛
  `redact_text` برای خروجی CLI هم استفاده می‌شود.
- `scan_secrets.py` در CI روی درخت کاری و **کل تاریخچه** اجرا می‌شود
  (`.github/workflows/secret-scan.yml`).
- `.gitignore` شامل `.env`, `master.key`, `*.session`, `data/`, `logs/`,
  `reports/`, `credentials/`, `token*`, `*.pem`, `*.key` است.
- **ریسک باقی‌مانده:**
  - K-040: `.gitignore` تاریخچه را پاک نمی‌کند.
  - K-042: GitHub Secret Scanning در پنل فعال نشده است (اقدام دستی مالک).
  - K-041: Gitleaks نصب نیست؛ فقط اسکنر داخلی.

## ۶. ریسک‌های شناسایی‌شده

| # | ریسک | شاهد | شدت | پیشنهاد |
|---|---|---|---|---|
| S-1 | DB و session روی دیسک رمزنگاری نشده‌اند | `connection.py`, `data/user.session` | بالا | BitLocker/SQLCipher یا رمزنگاری فیلدهای PII |
| S-2 | `MPP_MASTER_KEY` در env، کلید را از فایل خارج می‌کند | `crypto.py::_env_key` | متوسط | فقط برای CI؛ در تولید DPAPI |
| S-3 | Secret path وب‌هوک ابری، احراز هویت واقعی نیست | `cloud/src/index.js` | متوسط | تأیید امضای Telegram (`X-Telegram-Bot-Api-Secret-Token`) |
| S-4 | مجوز ادمین فقط بر پایهٔ `telegram_user_id` است | `AdminBot._allowed` | متوسط | ثبت audit (هست) + هشدار ورود ادمین جدید |
| S-5 | داشبورد بدون CSRF token، فقط Origin | `dashboard.py` | کم | Origin کافی است؛ افزودن token دفاع عمقی |
| S-6 | اسکن Secret در GitHub خودکار نیست | K-042 | متوسط | فعال‌سازی Secret Scanning + Dependabot |
| S-7 | وابستگی‌های پایتون pin نشده‌اند (`>=`) | `pyproject.toml` | متوسط | lockfile/`pip-compile` برای بازتولیدپذیری |
| S-8 | هیچ تست نفوذ/DAST وجود ندارد | — | کم | خارج از محدودهٔ این مرحله |

## ۷. آنچه امن است (تأییدشده)

- هیچ Secret یا دادهٔ واقعی در فایل‌های tracked پیدا نشد (بازرسی `.gitignore` +
  اسکن قبلی ثبت‌شده در `docs/project-memory/CHANGELOG.md`).
- هیچ مسیر کدی توکن را در HTML/JSON/لاگ چاپ نمی‌کند (بازرسی `store.py`,
  `dashboard.py`, `logging_setup.py`).
- عملیات ارسال با گیت‌های `live_confirmed`, `arm`, kill switch و تونل اجباری
  محافظت می‌شود؛ رابط‌ها راه دور زدن ندارند.
- ابر، توکن‌ها را رمزنگاری‌شده نگه می‌دارد و امضای HMAC با مقایسهٔ زمان‌ثابت
  بررسی می‌شود.
