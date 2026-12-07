# CLOUD_INFRASTRUCTURE_AUDIT — ممیزی ابر و دسترس‌پذیری ۲۴/۷

**خلاصهٔ یک‌خطی:** لایهٔ ابری **منتشر شده و زنده است** (commit `a959036`)، ولی
«۲۴/۷ کامل» فقط تا حد پاسخ‌های سبک و صف‌شدن کارها تأیید می‌شود؛ اجرای Jobهای
سنگین با کامپیوتر خاموش هنوز آزموده نشده است.

> **به‌روزرسانی حین ممیزی:** در جریان این بازرسی، commit `a959036`
> («Deploy the always-on Workers layer…») به `main` اضافه شد. این سند پس از آن
> بازبینی و اصلاح شد؛ سطرهای قبلی که «استقرار تأییدنشده» بودند، منسوخ‌اند.

---

## ۱. اجزای موجود در کد

| جزء | فایل | نقش |
|---|---|---|
| Worker entry | `cloud/src/index.js` | مسیرها: `/health`, `/tg/<key>/webhook`, `/api/infra`, `/api/webhooks`, `/engine/*` |
| D1 | `cloud/src/db.js` + `cloud/migrations/0001_init.sql` | آینهٔ ربات‌ها/پلن‌ها/jobs/events |
| Queue | `wrangler.jsonc` (`QUEUE_JOBS` → `mpp-jobs` + DLQ) | اطلاع‌رسانی/retry، نه منبع حقیقت |
| Durable Object | `cloud/src/presence.js::EnginePresence` | presence موتور و مسیردهی |
| Cron | `*/5 * * * *` | نگهبانی و بازگردانی webhook |
| Light engine | `cloud/src/light.js` | پاسخ سبک در ربات: منو، پلن، خرید، رسید |
| Telegram API | `cloud/src/telegram.js` | ارسال/دریافت با توکن رمزنگاری‌شده |
| Webhooks | `cloud/src/webhooks.js` (untracked) | ثبت/حذف webhook ربات‌ها |
| Engine API | `cloud/src/engine.js` | `heartbeat`, `sync`, `claim`, `result` با HMAC |
| Crypto | `cloud/src/crypto.js` | HMAC-SHA256، AES-GCM توکن‌ها، مقایسهٔ زمان‌ثابت |

## ۲. آنچه وقتی PC خاموش است (طراحی)

1. Telegram آپدیت را به webhook ابری می‌فرستد (نه به PC).
2. `light.js` پاسخ‌های سبک را می‌دهد (منو/پلن/خرید/رسید).
3. job در D1 (`jobs`) ثبت و در Queue اعلام می‌شود.
4. وقتی موتور محلی روشن شد: `heartbeat` → `sync` → `claim` → اجرا → `result`.

## ۳. آنچه **واقعاً** اجرا می‌شود (ارزیابی)

| پرسش | پاسخ |
|---|---|
| آیا Worker منتشر شده؟ | **بله — تأیید مستقل در همین ممیزی.** `GET /health` روی `https://mpp-hybrid.alinaziri1381.workers.dev` پاسخ داد: `{"ok":true,"d1":"ok","engine_state":"offline"}` |
| آیا Webhook تلگرام روی Worker تنظیم شده؟ | تأییدنشده |
| آیا D1 ساخته شده؟ | `database_id` در `wrangler.jsonc` هست، اما ساخت/مهاجرت واقعی تأییدنشده |
| آیا Queue/DLQ ساخته شده؟ | فقط پیکربندی؛ تأییدنشده |
| آیا تست یکپارچه با Cloudflare اجرا شده؟ | K-050: «`wrangler dev/deploy` اجرا نشده» |
| آیا با خاموش بودن PC سرویس زنده می‌ماند؟ | **نه به‌صورت تأییدشده** |

## ۴. وابستگی‌های ماشین محلی

| وابستگی | اثر در نبود PC |
|---|---|
| SQLite (`data/mpp.db`) | کل موتور ارسال، مشتری، اعتبار، صف |
| Session تلگرام (`data/user.session`) | join/افزودن ربات/ارسال با اکانت شخصی |
| DPAPI/`master.key` | رمزگشایی توکن‌ها |
| تونل محلی (Xray/xhttp) | مسیر Bot API؛ بدون آن ارسال fail-closed |
| فایل‌های رسانه (`data/media`) | ارسال رسانه |
| پوشهٔ بکاپ | نگهداری نسخه‌ها |

## ۵. ریسک‌ها و شکاف‌ها

| # | ریسک | شاهد | شدت |
|---|---|---|---|
| C-1 | «۲۴/۷» فقط تا حد پاسخ سبک/صف تأیید شده؛ اجرای Job سنگین در حالت Offline دیده نشده | K-050 PARTIAL، T-017 | متوسط (کاهش یافت) |
| C-2 | تعارض `getUpdates` (محلی) و `setWebhook` (ابری) | `telegram_bot.py::delete_webhook` + `webhooks.js` | بالا در اجرای هم‌زمان |
| C-2b | تونل محلی مالک به Bot API نمی‌رسد (TLS EOF؛ DNS آلوده) | K-052؛ تغییر `socks5h` | بالا در محیط فعلی |
| C-3 | بودجهٔ D1 رایگان (۱۰۰k نوشتن/روز، ۵۰ کوئری/invocation) | K-048 | متوسط |
| C-4 | Webhook با مسیر مخفی، بدون تأیید هدر secret تلگرام | `cloud/src/index.js` | متوسط |
| C-5 | نسخهٔ `compatibility_date: 2026-01-15` و نبود CI ابری | `wrangler.jsonc`, `.github/workflows` | متوسط |
| C-6 | `webhooks.js` **untracked** است | `git status` | بالا اگر commit ناقص انجام شود |
| C-7 | R2 استفاده نمی‌شود؛ رسانهٔ ابری/استوری ابری ندارد | `cloud/src` | کم |
| C-8 | نبود Docker/اجرای جایگزین ویندوز | جست‌وجو | متوسط (وابستگی به ویندوز) |
| C-9 | هیچ alerting/PagerDuty/uptime monitor وجود ندارد | — | متوسط |
| C-10 | D1 آینهٔ کامل نیست (digest مشتریان) | `hybrid/service.py::_customers_digest` | کم (عمدی) |

## ۶. جمع‌بندی

- **طراحی ابری خوب است:** امضای HMAC، رمزنگاری توکن، D1 به‌عنوان منبع حقیقت،
  Queue فقط به‌عنوان اعلان (پس تکرار queue باعث تکرار عملیات نمی‌شود).
- **منتشر شده است و `/health` سبز است** (تأیید مستقل با curl در ۲۰۲۶-۱۲-۰۶).
  در همان پاسخ، `engine_state: offline` بود؛ یعنی در لحظهٔ بررسی، موتور ویندوز
  آنلاین نبود — همان حالتی که «۲۴/۷» باید پوشش دهد.
- **هنوز تأییدنشده:** پاسخ `/plans` و اجرای یک Job سنگین در حالت خاموش بودن PC؛
  طبق `PENDING_TASKS.md` این مورد `PARTIAL` است.
- **گام حداقلی برای ادعای ۲۴/۷:** استقرار staging، تست خاموش/روشن کردن PC،
  تست دو باره webhook/polling، و مانیتور uptime.
