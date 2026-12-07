# TESTING_STRATEGY — استراتژی تست نسل بعد

**مبنا:** ۹۱۵ تست جمع‌آوری‌شده (`pytest --collect-only -q`) در ۹۶ فایل.
این مجموعه **قرارداد رفتاری** است و تا پایان مهاجرت باید سبز بماند.

---

## ۱. لایه‌های تست

| لایه | هدف | ابزار | سرعت |
|---|---|---|---|
| Unit | توابع خالص (formatter, error_policy, gate) | pytest | ثانیه |
| Integration (DB) | صف/claim/transaction/migration | pytest + SQLite موقت | ثانیه |
| Adapter contract | Bot API/MTProto جعلی، نگاشت خطا | fake transport | ثانیه |
| Worker lifecycle | heartbeat/claim/lease/result | سرور جعلی + mock clock | ثانیه |
| Cloud (Node) | مسیرها، D1، امضا، webhook | `node --test` + D1 محلی | ثانیه |
| Offline/online | خاموشی Worker، بازگشت، backlog | شبیه‌ساز | دقیقه |
| Multi-tenant | انزوا، نقش، ۴۰۳ | pytest | ثانیه |
| UI | Tk smoke، RTL، فوکوس | pytest + Tk | ثانیه |
| E2E | مسیر خرید/ارسال با سرویس جعلی | pytest | دقیقه |
| Chaos | kill وسط ارسال، قطع شبکه | تست دستی/اسکریپت | دقیقه |

## ۲. ماتریس CI

| Job | چه چیزی | بلاک‌کننده |
|---|---|---|
| `py-lint` | ruff | بله |
| `py-unit` | unit+integration | بله |
| `py-full` | ۹۱۵ تست | بله روی PR |
| `cloud-test` | `node --test` | بله |
| `migration-test` | اجرای v1→v30 روی کپی + v31 | بله |
| `secret-scan` | درخت + تاریخچه | بله |
| `size-gate` | فایل > ۱۰۰۰ خط (allowlist) | هشدار |

## ۳. بررسی سه تست SOCKS (انجام‌شده در این میسیون)

**واقعیت تغییر:** `mpp/config.py::telegram_proxy_url` رشتهٔ پروکسی را از
`socks5://` به `socks5h://` تغییر داده است (commit `a959036`)، با دلیل مستند:
«DNS سمت تونل، نه resolver محلیِ آلوده». این تغییر **عمدی** است و K-052
(خطای TLS EOF در تونل مالک) آن را توضیح می‌دهد.

**چرا تست‌ها قرمز شدند:** سه assert رشتهٔ قدیمی را انتظار داشتند:

- `tests/test_ai_proxy.py::test_ai_settings_expose_the_tunnel_route_for_the_panel`
- `tests/test_tunnel_proxy.py::test_config_loads_personal_account_and_proxy`
- `tests/test_tunnel_proxy.py::test_set_proxy_and_proxy_commands_share_one_setting`

**اصلاح انجام‌شده:** فقط انتظار تست به `socks5h://` تغییر کرد؛ رفتار کد دست‌نخورده
ماند. تست‌هایی که خودشان URL ورودی `socks5://` می‌سازند (dialer/status) تغییر
نکردند، چون قرارداد ورودی کاربر را می‌سنجند.

**شاهد:** `pytest tests/test_ai_proxy.py tests/test_tunnel_proxy.py -q` → **۲۹ passed**؛
`ruff check .` → All checks passed.

**درس برای آینده:** هر تغییر رشتهٔ قراردادی (URL، کد خطا، نام تنظیم) باید هم‌زمان
تست و مستندات را به‌روز کند؛ وگرنه «تغییر درست» به‌شکل «شکست تست» دیده می‌شود.

## ۴. تست ابر بدون تلگرام واقعی

1. `wrangler dev --local` + D1 محلی (یا `node:sqlite` در تست Node).
2. سرور جعلی Bot API (همان الگوی `tests/` فعلی) برای `setWebhook`/`sendMessage`.
3. تست امضا: timestamp قدیمی/امضای غلط → 401.
4. تست webhook secret: هدر غلط → 401 بدون پردازش.
5. تست idempotency: `result` تکراری → یک رکورد.
6. تست آفلاین: heartbeat قطع → cron رویداد می‌سازد؛ job دست‌نخورده می‌ماند.

## ۵. پذیرش هر ماژول (خلاصه)

| ماژول | معیار پذیرش |
|---|---|
| Queue | claim اتمیک؛ هیچ delivery دو بار claim نشود (۱۰۰ رشته) |
| Delivery | temporary→retry، permanent→بدون retry، ambiguous→unknown |
| Gate | SQL و Python همیشه یک پاسخ بدهند (property test) |
| Rate limiter | ری‌استارت burst نکند؛ FloodWait باعث افزایش فاصله شود |
| Cloud jobs | claim/result idempotent؛ lease منقضی → unknown |
| Cooperation | batch=5 اتمیک؛ ربات غایب → completed نشود |
| Multi-tenant | ۵ تست انزوا در `MULTI_TENANT_DESIGN.md` |
| UI | هر صفحه بدون خطای کنسول؛ ناوبری کیبورد |
| Migration | v30→v31 بدون از دست رفتن شمارش |

## ۶. تست‌های ممنوع/خطرناک

- هیچ تستی به تلگرام واقعی، D1 تولیدی یا حساب واقعی وصل نمی‌شود.
- هیچ تستی `data/mpp.db` زنده را تغییر نمی‌دهد (کپی موقت).
- تست شبکه با timeout کوتاه و بدون retry واقعی.

## ۷. معیار خروج تست

- ۹۱۵ تست موجود سبز + تست‌های جدید هر فاز.
- پوشش ماژول‌های جدید ≥ ۸۰٪ (خط).
- هیچ تست flaky پذیرفته نمی‌شود؛ یا قطعی شود یا حذف با دلیل.
