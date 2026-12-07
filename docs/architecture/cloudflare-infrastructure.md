# زیرساخت Cloudflare — **TESTED (محلی)، هنوز منتشر نشده**

**وضعیت: `TESTED` در تاریخ ۲۰۲۶-۱۲-۰۷.**

> `/start` در لبه فقط برای رباتی جواب داده می‌شود که منوی برندش در D1 ذخیره شده
> باشد (`mainKeyboard(config)` غیرخالی). ربات مدیر کانفیگ برند ندارد و منوی هاب
> را از SQLite ویندوز می‌سازد، پس `/start` آن به موتور صف می‌شود؛ وگرنه کاربر یک
> «سلام!» بدون دکمه می‌دید (K-062). کد در `cloud/` است: Worker با D1، Queues،
یک Durable Object (`EnginePresence`) و Cron پنج‌دقیقه‌ای. تست‌های Node با D1 واقعی
(`node:sqlite`) سبز هستند. **هنوز روی حساب Cloudflare منتشر نشده** و وب‌هوک واقعی
تلگرام آزمایش نشده است (T-016/T-017). `wrangler dev` هم در این محیط اجرا نشده، چون
Wrangler نصب نیست.

> هیچ مقدار توکن، Account ID یا Zone ID در این سند نیست. فقط **نام** متغیر.

---

## ۰. آنچه امروز واقعاً وجود دارد (۲۰۲۶-۱۲-۰۶)

```text
Telegram ──webhook──▶ Worker (cloud/src/index.js)
                        ├── D1 MPP_DB       : bots, plans, payments, customers,
                        │                     jobs, engines, incidents, events
                        ├── Queues QUEUE_JOBS: اعلان Job + DLQ (mpp-jobs-dlq)
                        ├── Durable Object   : EnginePresence (heartbeat/offline)
                        └── Cron */5         : lease منقضی، موتور آفلاین، پاک‌سازی
Windows Engine ──HMAC-signed HTTPS──▶ /engine/{heartbeat,sync,claim,result}
Desktop panel  ──Bearer ADMIN_TOKEN──▶ /api/infra
```

مرجع دقیق فایل‌ها، دستورهای استقرار و برآورد هزینه: [`cloud/README.md`](../../cloud/README.md).

## ۱. توپولوژی پیشنهادی

```text
Telegram ──webhook──▶ Worker (edge)
                        ├── D1 (SQLite)          : مشتری، اشتراک، تعرفه، سفارش، صف
                        ├── KV                    : تنظیمات عمومی، Feature Flags
                        ├── Queues                : کارهای وابسته به Windows
                        ├── Cron Triggers         : انقضا/یادآوری/جمع‌بندی
                        └── R2 (اختیاری)          : فایل‌های عمومی برند (بدون دادهٔ مشتری)

Windows Engine ──HTTPS──▶ Worker (endpoint موتور: heartbeat + claim + result)
```

## ۲. اجزا و نقش هرکدام

| جزء | کاربرد | چرا |
|---|---|---|
| **Worker** | وب‌هوک، API سبک، endpoint موتور | بدون سرور، تأخیر کم، مقیاس خودکار |
| **D1** | دادهٔ رابطه‌ای غیرحساس | SQL آشنا، کافی برای مشتری/اشتراک/صف |
| **KV** | تنظیمات و Flags | خواندن سریع، تغییر نادر |
| **Queues** | صف پایدار کارها | retry و DLQ بدون کد صف دستی |
| **Cron Triggers** | انقضای اشتراک، یادآوری، گزارش | بدون کرون‌جاب بیرونی |
| **R2** | تصاویر عمومی لندینگ/برند | خروجی ارزان، بدون دادهٔ حساس |

**Durable Objects** فقط اگر قفل توزیع‌شدهٔ واقعی لازم شد (lease دقیق‌تر از Queues).

## ۳. مرز داده (تکرار عمدی، چون حیاتی است)

| داده | در Cloud؟ |
|---|---|
| Session اکانت تلگرام | ❌ هرگز |
| `api_hash` / `api_id` (مقدار) | ❌ هرگز |
| توکن ربات (مقدار) | ❌ هرگز — فقط در Worker Secret برای وب‌هوک، اگر لازم شد |
| رسانهٔ اصلی | ❌ |
| نام و `chat_id` گروه مقصد | ⚠️ حداقل؛ ترجیحاً فقط شناسهٔ داخلی |
| شماره تلفن مشتری | ⚠️ فقط اگر لازم؛ هش‌شده در غیر این صورت |
| وضعیت اشتراک، اعتبار، شمارهٔ سفارش | ✅ |

## ۴. متغیرها و Secretها (نام‌ها، بدون مقدار)

| نام | نوع | محل تنظیم |
|---|---|---|
| `CF_ACCOUNT_ID` | متغیر غیرحساس | تنظیمات پروژه |
| `CF_API_TOKEN` | Secret | `wrangler secret put` / پنل Cloudflare |
| `MPP_BOT_TOKEN` | Secret (اگر وب‌هوک لازم شد) | `wrangler secret put` |
| `ENGINE_SHARED_SECRET` | Secret | `wrangler secret put` — احراز موتور |
| `MPP_DB` (binding D1) | Binding | `wrangler.toml` |
| `QUEUE_JOBS` (binding Queues) | Binding | `wrangler.toml` |

هیچ‌کدام از این‌ها در `.env.example` یا مخزن مقدار ندارند. رویهٔ چرخش:
[`SECRET_MANAGEMENT.md`](../security/SECRET_MANAGEMENT.md).

## ۵. مهاجرت D1

- مهاجرت‌ها نسخه‌دار و فقط افزایشی (additive) باشند؛ هیچ ستون یا سطر موجود بازنویسی نشود.
- هر مهاجرت پیش از اعمال، در محیط محلی (`wrangler d1 migrations apply --local`) تست شود.
- بکاپ پیش از مهاجرت روی محیط واقعی الزامی است.

## ۶. توسعه و استقرار محلی

```bash
# پیش‌نیاز: Node.js و Wrangler
npm create cloudflare@latest      # یا افزودن wrangler به پروژه
npx wrangler dev                  # اجرای محلی Worker + D1 محلی
npx wrangler deploy               # فقط پس از تأیید مالک
```

قواعد انتشار (AGENTS.md بند ۶):

1. تست محلی با `wrangler dev` سبز.
2. مسیرهای وب‌هوک و احراز موتور تست‌شده (شامل درخواست بدون امضا → `401`).
3. بررسی نبود Secret در خروجی build.
4. `wrangler secret put` برای مقادیر، هرگز در فایل.
5. سپس `wrangler deploy`.

## ۷. کارهای باز (T-010 … T-015)

- [ ] تأیید مالک برای انتخاب Cloudflare به‌عنوان سرویس Cloud (T-010)
- [ ] سقف هزینهٔ ماهانه
- [ ] طراحی نهایی اسکیمای D1
- [ ] تصمیم دربارهٔ Durable Objects در مقابل Queues برای lease
- [ ] تعریف قرارداد endpoint موتور (نسخه‌دار، با امضا)

## ۸. محدودیت‌های شناخته‌شدهٔ پیاده‌سازی

- لبهٔ ابری **درگاه عضویت (MembershipGate) و دستیار AI را اجرا نمی‌کند**؛ این‌ها به Job
  سپرده می‌شوند و وقتی موتور آفلاین است، کاربر پیام «در صف» می‌گیرد (K-049).
- آینهٔ مشتریان در D1 با digest همگام می‌شود؛ تغییر مستقیم D1 بیرون از موتور پشتیبانی
  نمی‌شود.
- آدرس `webhook_url` از origin درخواست ساخته می‌شود؛ با دامنهٔ اختصاصی، همان دامنه
  مبنای ثبت وب‌هوک می‌شود.
- هیچ Session/`api_hash` و هیچ رسانه‌ای در Cloud نیست؛ بازرسی با تست `token_enc` و
  بازبینی اسکیما انجام می‌شود.
