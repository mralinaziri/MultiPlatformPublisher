# MPP Hybrid Cloud — لایهٔ همیشه‌آنلاین (Cloudflare)

این پوشه Worker مستقلِ لایهٔ ابری است. با خاموش بودن کامپیوتر مالک:

- وب‌هوک ربات‌های تلگرام همین‌جا دریافت و تأیید می‌شود (تلگرام پاسخ ۲۰۰ می‌گیرد،
  پس آپدیت دوباره فرستاده نمی‌شود و گم نمی‌شود).
- دستورهای سبک (`/start`، `/plans`، `/status`، منوها، صفحهٔ کارت) از D1 پاسخ داده می‌شوند.
- هر کاری که به دیتابیس محلی، MTProto، رسانه، هوش مصنوعی یا فایل نیاز دارد به‌صورت
  یک Job پایدار در D1 ثبت می‌شود و با روشن شدن کامپیوتر، موتور ویندوز آن را برمی‌دارد.
- وضعیت موتور (Online / Stale / Offline) از Heartbeat و leaseها تعیین می‌شود.

> این Worker **سرور همیشه‌روشن با پردازش طولانی نیست** و به‌عنوان چنین چیزی استفاده
> نمی‌شود: هر درخواست چند کوئری D1 و حداکثر یکی‌دو فراخوانی Bot API دارد.

---

## ۱. فایل‌ها

| فایل | نقش |
|---|---|
| `src/index.js` | مسیرها، دریافت وب‌هوک، API وضعیت مالک، مصرف‌کنندهٔ صف، Cron |
| `src/light.js` | پاسخ‌های سبک و تصمیم «سبک است یا Job» |
| `src/engine.js` | `heartbeat` / `sync` / `claim` / `result` و ساخت Job |
| `src/presence.js` | Durable Object برای وضعیت زندهٔ موتور و تایمر Offline |
| `src/crypto.js` | امضای HMAC درخواست‌های موتور، مقایسهٔ ثابت‌زمان، رمزنگاری AES-GCM توکن |
| `src/telegram.js` | کلاینت حداقلی Bot API برای پاسخ‌های لبه |
| `migrations/0001_init.sql` | اسکیمای D1 (فقط افزودنی) |
| `test/` | تست‌های Node با D1 واقعی (`node:sqlite`) و Bot API جعلی |

## ۲. استقرار (یک‌بار)

```bash
cd cloud
npm install -D wrangler
npx wrangler login

# ۱) دیتابیس و صف‌ها
npx wrangler d1 create mpp-hybrid          # database_id را در wrangler.jsonc بگذار
npx wrangler queues create mpp-jobs
npx wrangler queues create mpp-jobs-dlq

# ۲) اسکیمای D1
npx wrangler d1 migrations apply mpp-hybrid --remote

# ۳) Secretها (مقدار هرگز در فایل یا مخزن نیست)
npx wrangler secret put ENGINE_SHARED_SECRET   # همان مقدار MPP_ENGINE_SECRET روی ویندوز
npx wrangler secret put TOKEN_KEY              # کلید رمزنگاری توکن ربات‌ها در D1
npx wrangler secret put ADMIN_TOKEN            # همان مقدار MPP_CLOUD_ADMIN_TOKEN

# ۴) انتشار
npx wrangler deploy
```

خروجی `deploy` یک URL مثل `https://mpp-hybrid.<account>.workers.dev` می‌دهد؛ همان را
در `config/settings.toml` زیر `[cloud] base_url` بگذارید.

### تنظیم سمت ویندوز

```toml
[cloud]
enabled = true
base_url = "https://mpp-hybrid.<account>.workers.dev"
heartbeat_seconds = 20
claim_interval_seconds = 0.5
claim_wait_seconds = 8
sync_interval_seconds = 300
webhook_managed = true
```

و در `.env` (git-ignored):

```text
MPP_ENGINE_SECRET=<همان مقدار secret>
MPP_CLOUD_ADMIN_TOKEN=<همان مقدار secret>
```

سپس:

```bash
mpp cloud check     # /health
mpp cloud sync      # آینهٔ ربات/پلن/مشتری + ثبت webhook هر ربات
mpp cloud status    # وضعیت موتور، صف و ربات‌ها
```

`mpp run --confirm-live` موتور ترکیبی را هم بالا می‌آورد (Heartbeat + دریافت Job).
برای بازگشت کامل به long polling: `mpp cloud webhooks --delete`.

## ۳. قرارداد صف و عدم تکرار

| فیلد | معنا |
|---|---|
| `job_id` | UUID؛ کلید idempotency در دو طرف |
| `kind` | `bot_update` / `channel_post` / `admin_update` / `ping` |
| `state` | `queued` → `leased` → `done` / `failed` / `unknown_result` |
| `attempts` | با هر claim یک واحد؛ سقف `max_attempts` = ۵ |
| `lease_until` | مهلت قفل؛ Cron منقضی‌شده را برمی‌گرداند |

- تحویل **pull** است: موتور از D1 claim می‌کند؛ Queue فقط اعلان/عقب‌افتادگی و DLQ است،
  پس گم‌شدن یا تکرار پیام صف هیچ عملیاتی را دوباره اجرا نمی‌کند.
- موتور پیش از اجرا در جدول محلی `processed_cloud_jobs` نگاه می‌کند؛ `done` یا
  `unknown_result` فقط دوباره **گزارش** می‌شود، دوباره **اجرا** نمی‌شود.
- کار نیمه‌تمام (`running` محلی) برای عملیات غیرتکرارپذیر `unknown_result` می‌شود
  (ADR-007) و در پنل برای تصمیم مدیر دیده می‌شود.

## ۴. مرز داده

| داده | در Cloud |
|---|---|
| Session تلگرام، `api_hash` | ❌ هرگز |
| رسانه و فایل | ❌ هرگز |
| توکن ربات | ⚠️ فقط رمزنگاری‌شده با AES-GCM در D1 (`TOKEN_KEY`) |
| شمارهٔ کارت، پلن، وضعیت اشتراک، اعتبار | ✅ حداقل لازم برای پاسخ لبه |
| شمارهٔ تلفن، آیدی گروه مقصد، نام گروه | ❌ همگام نمی‌شود |

## ۵. هزینه (پلن رایگان، بررسی ۲۰۲۶-۱۲-۰۶)

| سرویس | سقف رایگان | برآورد این پروژه |
|---|---|---|
| Workers | ۱۰۰٬۰۰۰ درخواست/روز، ۱۰ms CPU هر فراخوانی، ۵۰ subrequest | چند هزار درخواست/روز در اوج |
| D1 | ۵M خواندن/روز، ۱۰۰٬۰۰۰ نوشتن/روز، ۵GB، ۵۰۰MB هر DB، ۵۰ کوئری هر invocation | نوشتن‌ها فقط هنگام تغییر داده؛ آینهٔ مشتری با digest |
| Queues | ۱۰٬۰۰۰ عملیات/روز، نگهداری ۲۴ ساعت | یک پیام به‌ازای هر Job |
| Durable Objects | فقط SQLite-backed در پلن رایگان، ۵GB | یک آبجکت برای حضور موتور |
| Cron | ۵ دقیقه یک‌بار | ۲۸۸ اجرا/روز |

اگر تعداد مشتریان از چند صد گذشت، آینهٔ کامل در هر sync به سقف نوشتن D1 نزدیک می‌شود؛
راه‌حل‌ها به‌ترتیب: افزایش `sync_interval_seconds`، سپس پلن Paid یا انتقال آینه به
صفحه‌بندی delta. این محدودیت در `docs/project-memory/KNOWN_ISSUES.md` ثبت شده است.

## ۶. تست محلی

```bash
cd cloud
node --test test/*.test.mjs
```

تست‌ها بدون شبکه اجرا می‌شوند: D1 واقعی روی `node:sqlite`، صف در حافظه، و Bot API جعلی.
`wrangler dev` در این محیط اجرا نشده است (Wrangler نصب نیست)؛ پیش از اولین انتشار واقعی
باید `npx wrangler dev` و سپس تست وب‌هوک واقعی تلگرام انجام شود.
