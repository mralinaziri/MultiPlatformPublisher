# SECURITY_ARCHITECTURE — معماری امنیت هدف

**مدل تهدید کوتاه:** لو رفتن توکن ربات/اعتبارنامه در Git یا لاگ · دسترسی مشتری
به دادهٔ مشتری دیگر · جعل درخواست engine/webhook · از دست رفتن کلید و داده ·
سوءاستفادهٔ همکار · اجرای دستور مدیریتی توسط غیرمالک.

---

## ۱. سلسله‌مراتب کلید

```text
[Cloud]  Workers Secret TOKEN_KEY ──AES-GCM──▶ bot tokens, webhook secrets
         Workers Secret ENGINE_SHARED_SECRET ──HMAC──▶ engine API
         Workers Secret ADMIN_TOKEN ──Bearer──▶ admin API
[Local]  DPAPI (machine+user) ──▶ master.key ──AES-GCM──▶ api_credentials, sessions config
         recovery key (offline, جدا از بکاپ) ──▶ بازیابی روی ماشین دیگر
```

قواعد:

1. کلید ابر هرگز در D1، لاگ یا پاسخ API نیست.
2. کلید محلی هرگز در Git/بکاپ داده نیست.
3. `AAD` شامل `bot_id`/`account_id` است تا cipher جابه‌جا نشود.
4. چرخش کلید (rotation) بدون قطع سرویس: نسخه‌دار (`key_id`) + بازرمزنگاری تدریجی.

## ۲. Secretها

| Secret | محل | دسترسی | چرخش |
|---|---|---|---|
| `TOKEN_KEY` | Workers Secret | فقط Worker | سالانه/در صورت شک |
| `ENGINE_SHARED_SECRET` | Workers Secret + config محلی | Worker + موتور | هر ۹۰ روز |
| `ADMIN_TOKEN` | Workers Secret + desktop | مالک فقط | هر ۹۰ روز |
| توکن ربات | cipher در D1 + cipher محلی | سرویس | هنگام تغییر ربات |
| `api_hash`/Session | فقط ماشین مالک | Telethon | هنگام login |
| `MPP_MASTER_KEY` | env (فقط CI/موقت) | — | ممنوع در تولید |

## ۳. احراز هویت و مجوز (RBAC)

| سطح | مکانیزم | شکست = |
|---|---|---|
| Telegram webhook | `X-Telegram-Bot-Api-Secret-Token` | 401، بدون پردازش |
| Engine API | HMAC + timestamp + request_id | 401 + event امنیتی |
| Admin API | Bearer + (اختیاری) Cloudflare Access | 403 |
| Desktop | اجرای محلی + قفل single-instance | — |
| ربات مدیر | `admin_ids` + `bot_admins` | نادیده‌گرفتن فرمان |
| مشتری | telegram_user_id → tenant | «دسترسی ندارید» |
| همکار | فقط وظیفهٔ خودش | 403 |

اصل: **کمترین امتیاز**. هیچ endpoint مدیریتی از داخل webhook تلگرام اجرا نمی‌شود.

## ۴. رمزنگاری داده

| داده | در حال استراحت | در انتقال |
|---|---|---|
| توکن ربات (ابر) | AES-GCM (`TOKEN_KEY`) | TLS |
| توکن ربات (محلی) | AES-GCM + DPAPI | — |
| Session | فایل Telethon (پیشنهاد: SQLCipher/BitLocker) | MTProto |
| SQLite | BitLocker فوری؛ SQLCipher فاز ۵ | — |
| D1 | رمزنگاری سرویس Cloudflare | TLS |
| بکاپ | AES-GCM با کلید مستقل + offsite | TLS |
| PII | حداقل‌سازی؛ ماسک در لاگ/گزارش | — |

## ۵. لاگ و مشاهده‌پذیری امن

- `RedactionFilter` فعلی حفظ و به Worker هم اعمال می‌شود (توکن/session/phone/hex).
- لاگ ابری هرگز payload کامل update را ذخیره نمی‌کند؛ فقط `update_id` و نوع.
- دسترسی به لاگ فقط مالک؛ export لاگ بدون Secret.
- رویدادهای امنیتی: امضای نامعتبر، webhook secret غلط، login ناموفق، rotation.

## ۶. GitHub و زنجیرهٔ تأمین

| کنترل | وضعیت هدف |
|---|---|
| اسکن Secret در CI (درخت + تاریخچه) | الزامی |
| GitHub Secret Scanning + Push Protection | فعال (K-042) |
| Dependabot | فعال |
| lockfile پایتون و npm | الزامی |
| بازبینی diff قبل از commit | رویه |
| مخزن خصوصی برای داده/کانفیگ | الزامی |

## ۷. تهدیدها و کاهش‌ها

| تهدید | کاهش |
|---|---|
| جعل webhook | secret token + URL غیرقابل‌حدس + rate limit |
| replay درخواست engine | timestamp ±۵min + request_id |
| سرقت توکن از D1 | cipher با کلید Workers Secret |
| مشتری دادهٔ دیگری را ببیند | tenant در همهٔ queryها + تست انزوا |
| همکار لینک گروه بگیرد و سوءاستفاده کند | لینک چرخشی، محدودیت وظیفه، تعلیق |
| مدیر جعلی در ربات | allowlist + audit + هشدار |
| بکاپ لو برود | رمزنگاری + کلید جدا + offsite |
| از دست رفتن کلید | escrow + رویهٔ بازیابی مستند |

## ۸. تصمیم‌های باز امنیتی

- `OPEN-6`: Cloudflare Access برای Admin API یا Bearer کافی است؟
- `OPEN-7`: SQLCipher (وابستگی جدید) یا BitLocker کافی است؟
- `OPEN-8`: آیا PII در D1 نگه داشته شود یا فقط hash/شناسه؟

ADR مرجع: ADR-110.
