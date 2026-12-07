# TARGET_ARCHITECTURE — معماری هدف MPP نسل بعد

**وضعیت:** طراحی · **تاریخ:** ۲۰۲۶-۱۲-۰۶ · **مبنای ممیزی:** `docs/audit/` (۱۱ سند)
**مبنا commit:** `19f51ba` (پس از `a959036` که لایهٔ ابری را منتشر کرد)
**این سند:** مرجعِ «معماری هدف». اسناد `docs/audit/` وضعیت **امروز** را ثبت می‌کنند.

> هیچ کدی در این میسیون نوشته نشد. تصمیم‌های معماری با شناسهٔ `ADR-1xx` در
> [`ARCHITECTURE_DECISIONS.md`](ARCHITECTURE_DECISIONS.md) با ساختار کامل
> (مسئله/راه‌حل/بدیل‌ها/مزایا/معایب/هزینه/ریسک/اثر مهاجرت) ثبت شده‌اند.

---

## ۱. اصول طراحی (غیرقابل‌مذاکره)

1. **یک منبع حقیقت برای هر داده.** D1 مالک وضعیت کسب‌وکار؛ SQLite مالک اجرا.
2. **هر عملیات قابل تکرار است، هر نتیجه قابل بازبینی.** idempotency key در مرز
   ابر/موتور اجباری است.
3. **نتیجهٔ نامشخص هرگز خودکار دوباره ارسال نمی‌شود** (سیاست فعلی حفظ می‌شود).
4. **Fail-Closed** برای ارسال/پول: نبود گیت = توقف، نه ارسال.
5. **هیچ Secret در مخزن، لاگ، پاسخ API یا فرانت‌اند نیست.**
6. **ابزار سبک در لبه، ابزار سنگین در موتور.** Cloudflare جایگزین Telethon نیست.
7. **هر قابلیت باید صریح بگوید «آفلاین چه می‌شود».**

## ۲. نمای سه‌سطحی

```mermaid
flowchart TB
  TG[Telegram Bot API] -->|webhook| EDGE
  CUST[Customer / Helper] --> TG
  subgraph CLOUD["A. Cloud Control Plane (Cloudflare)"]
    EDGE[Worker: webhook router]
    LIGHT[Light engine: menu / plans / receipts / status]
    JOBS[(D1: jobs, customers, plans, groups, coop)]
    Q[Queues: notification only]
    DO[Durable Object: EnginePresence]
    CRON[Cron */5: watchdog / lease / reminders]
    EDGE --> LIGHT --> JOBS
    LIGHT --> Q --> JOBS
    CRON --> JOBS
    EDGE --> DO
  end
  subgraph EXEC["B. Execution Workers (Windows, later any host)"]
    WRK[Worker runner]
    POLL[Bot API poller / webhook-consumer]
    MT[Telethon session]
    MEDIA[Media & album pipeline]
    DEL[Delivery engine: queue_manager + delivery_manager + error_policy + rate_limiter]
    WRK --> POLL
    WRK --> MT
    WRK --> MEDIA
    WRK --> DEL
  end
  subgraph ADMIN["C. Management App (Windows desktop)"]
    UI[One authoritative console]
    CFG[Config / sessions / bots / customers]
    OBS[Monitoring / logs / reports]
    UI --> CFG
    UI --> OBS
  end
  JOBS <-->|HMAC signed REST: heartbeat/sync/claim/result| WRK
  Q -.->|wake-up hint| WRK
  UI -->|local SQLite + cloud admin API| JOBS
  DEL -->|Bot API / MTProto| TG
```

## ۳. مسئولیت‌ها (مرز سخت)

| سطح | مسئول | هرگز مسئول نیست |
|---|---|---|
| **Cloud** | وب‌هوک، منوی مشتری/همکار، ثبت‌نام، پلن، اعتبار، سهمیه، ساخت Job، صف پایدار، زمان‌بندی اعلان، وضعیت، پایش ابری | دانلود/پردازش رسانهٔ سنگین، Telethon، ارسال انبوه، نگه‌داری Session |
| **Execution Worker** | جمع‌آوری از کانال، عملیات Bot API/MTProto، فوروارد، آلبوم، پردازش رسانه، تحویل زمان‌بندی‌شده، اجرای Job | تصمیم نهایی اشتراک/پول (فقط بازبینی دوم)، نمایش UI، نگه‌داری دادهٔ تجاری مرجع |
| **Desktop** | مدیریت مالک، مشتری، ربات، Session، گروه، تنظیمات، پایش، گزارش، کنترل دستی | دریافت وب‌هوک، نگه‌داری صف ابری، اجرای ارسال بدون موتور |

## ۴. جریان یک Job (هدف)

```mermaid
sequenceDiagram
  participant T as Telegram
  participant W as Worker (cloud)
  participant D as D1
  participant E as Windows Worker
  T->>W: webhook update (secret-token verified)
  W->>D: upsert bot/customer, validate subscription+quota
  W->>D: INSERT job(kind=forward, idem_key, payload_ref) state=queued
  W-->>T: light reply ("در صف")
  E->>W: POST /engine/heartbeat (HMAC)
  E->>W: POST /engine/claim {capabilities:[telegram_bot, telethon, media]}
  W->>D: atomic lease (state=leased, worker, expires)
  W-->>E: job payload
  E->>E: re-check gate + dedupe + format + send
  E->>W: POST /engine/result {status, remote_id, error_code}
  W->>D: state=done/failed/needs_review (idempotent by attempt_key)
  W-->>T: optional customer notification
```

## ۵. وضعیت ۲۴/۷ (خلاصه؛ جزئیات در `24_7_AVAILABILITY_DESIGN.md`)

| قابلیت | PC خاموش | PC روشن |
|---|---|---|
| پاسخ ربات (منو/پلن/وضعیت/رسید) | ✅ (Cloud) | ✅ |
| ثبت‌نام/تمدید/کسر اعتبار | ✅ (D1) | ✅ |
| ساخت و صف‌کردن Job | ✅ (D1) | ✅ |
| بررسی سهمیه/اشتراک | ✅ | ✅ |
| دریافت `channel_post` | ⚠️ فقط ثبت متادیتا (اختیاری) | ✅ کامل |
| دانلود رسانه/آلبوم | ❌ | ✅ |
| ارسال واقعی به مقصد | ❌ | ✅ |
| فوروارد اصل / MTProto / join | ❌ | ✅ |
| تأیید عضویت ربات در گروه | ✅ (Bot API از لبه) | ✅ |
| دستیار AI | ❌ تا فاز اختیاری | ✅ |

**جملهٔ صادقانه:** Cloudflare «در دسترس بودن ربات و پایداری کار» را می‌دهد، نه
«تحویل پیام». تحویل، تا وقتی هیچ Execution Worker آنلاین نیست، انجام نمی‌شود.

## ۶. تصمیم‌های کلیدی (خلاصهٔ ADR)

| ADR | تصمیم |
|---|---|
| ADR-101 | سه‌سطحی Cloud / Worker / Desktop با مرز مسئولیت سخت |
| ADR-102 | D1 منبع حقیقت کنترل‌پلین؛ Queue فقط اعلان |
| ADR-103 | پروتکل Worker با HMAC + lease + capability |
| ADR-104 | تک‌مصرف‌کنندهٔ آپدیت: webhook در حالت ابری، polling فقط در حالت محلی |
| ADR-105 | ماتریس صریح Bot API در برابر Telethon |
| ADR-106 | مالکیت داده: D1 تجاری، SQLite اجرایی |
| ADR-107 | همگامی رویدادمحور (outbox/inbox) با idempotency |
| ADR-108 | اعمال سهمیه/اعتبار در دو نقطه با یک قاعدهٔ مشترک |
| ADR-109 | UI مرجع: Tk فعلی کوتاه‌مدت، کنسول وب واحد میان‌مدت |
| ADR-110 | Secret: AES-GCM در ابر، DPAPI محلی، webhook secret token |
| ADR-111 | آشتی‌دهی نتیجهٔ نامشخص با بازبینی انسانی + شواهد |
| ADR-112 | حفظ ۹۱۵ تست به‌عنوان قرارداد رفتاری |
| ADR-113 | مهاجرت فازی با feature flag و dual-read |
| ADR-114 | هزینهٔ پایه صفر؛ مسیر ارتقا با آستانهٔ مشخص |
| ADR-115 | همکاری گروهی در دستهٔ پنج‌تایی با ایندکس جزئی یکتا |

## ۷. آنچه عمداً تغییر نمی‌کند

`core/queue_manager.py` · `core/delivery_manager.py` · `core/error_policy.py` ·
`core/rate_limiter.py` · `customers/gate.py` · `security/` · `cooperation/` ·
مهاجرت‌های v1..v30 · همهٔ تست‌های موجود.

این‌ها «هستهٔ اثبات‌شده» هستند و فقط **پشت اینترفیس** قرار می‌گیرند تا قابل
جابه‌جایی بین Workerهای مختلف باشند.

## ۸. محدودیت‌های پذیرفته‌شده

1. تحویل پیام بدون Worker آنلاین ممکن نیست (مگر ارسال سبک متنی از لبه که
   عمداً فقط برای اعلان‌های خود سیستم مجاز است).
2. MTProto/Session هرگز به ابر منتقل نمی‌شود.
3. حداقل هزینهٔ واقعی برای Queue/Workflow در حجم بالا: Workers Paid ($۵/ماه).
4. SQLite محلی تک‌نویسنده می‌ماند؛ مقیاس افقی در فاز بعد با D1/Postgres.

## ۹. تطبیق با ممیزی، تناقض‌ها و بررسی commit ابری

### ۹.۱. وضعیت واقعی مخزن (شاهد، نه ادعا)

| مورد | مقدار مشاهده‌شده | شاهد |
|---|---|---|
| HEAD | `19f51ba` — *Record edge send failures and expose recent bot events* | `git log -1` |
| commit ابری | `a959036` — *Publish Cloudflare worker…* (نویسنده: `MPP Maintainer <mpp@localhost>`، تاریخ `Sun Dec 6 21:56:36 2026 +0330`، co-author Codebuff) | `git show a959036 --stat` |
| سلامت Worker | `{"ok":true,"d1":"ok","engine_state":"offline","engine_age_seconds":null}` | `GET /health` روی `mpp-hybrid.alinaziri1381.workers.dev` |
| مجموعهٔ تست | ۹۱۵ تست در ۹۶ فایل | `pytest --collect-only -q` |
| اسکیمای SQLite | v30، ۶۶ جدول | `docs/audit/DATABASE_AUDIT.md` |

**دربارهٔ `a959036`.** این commit در جریان همین ممیزی ساخته شد (نه پیش از آن) و
سه چیز را با هم آورد: انتشار Worker روی Cloudflare، ثبت webhook از سمت ابر، و
تغییر پروکسی تلگرام به `socks5h://` همراه با user-agent. پیامدهای طراحی:

- «ابر وجود دارد» دیگر فرض نیست؛ ولی «ابر کامل است» هم نیست — `engine_state`
  همیشه `offline` است چون هیچ Execution Worker ثبت‌نام نکرده.
- `socks5h://` یعنی resolve نام دامنه در پروکسی انجام می‌شود؛ همان چیزی که تست‌های
  SOCKS انتظار داشتند و اکنون با کد هم‌راستا شده‌اند.

### ۹.۲. تناقض‌های اسناد و پاسخ معماری

| # | تناقض | واقعیت | تصمیم |
|---|---|---|---|
| ۱ | `hybrid-always-on.md` و `cloudflare-infrastructure.md` می‌گویند «منتشر نشده» | Worker منتشر شده و `/health` جواب می‌دهد | این دو سند در M14 بازنویسی/آرشیو می‌شوند؛ مرجع موقت همین سند + ADRها |
| ۲ | `system-overview.md` می‌گوید حساب‌ها موازی پردازش می‌شوند | کد به‌صورت سریال روی یک حلقه اجرا می‌کند | ADR-106 و `24_7_AVAILABILITY_DESIGN.md` سریال بودن را می‌پذیرند؛ موازی‌سازی با `account lease` در M06/M13 |
| ۳ | حافظهٔ پروژه ۸۴۷ تست ثبت کرده | شمارش واقعی ۹۱۵ است | ADR-112 عدد ۹۱۵ را مبنا می‌گذارد |
| ۴ | سه تست SOCKS قرمز بودند | انتظار تست `socks5://` بود، کد `socks5h://` | تست اصلاح شد (نه کد)؛ شاهد: ۲۹ passed در دو فایل، ۳ passed در تست هدفمند |
| ۵ | `cloudflare-infrastructure.md` از KV نام می‌برد | در `cloud/wrangler.jsonc` هیچ binding برای KV نیست | معماری هدف KV ندارد؛ وضعیت در D1 + DO نگه داشته می‌شود |
| ۶ | دو `ARCHITECTURE.md` موازی (ریشه و `docs/`) | دو روایت متفاوت از مرزها | SSOT مستندات در M14: یک سند، بقیه redirect/آرشیو |
| ۷ | دو تاریخ متفاوت برای بازنشستگی Tk | تصمیم یکسان، زمان‌بندی متفاوت | ADR-109: Tk مرجع کوتاه‌مدت تا M10، سپس فقط کنسول وب |

### ۹.۳. اثر این بررسی بر طراحی

1. مرز «ابر فقط کنترل‌پلین» با شاهد `engine_state=offline` تأیید شد: ابر اکنون
   هیچ پیامی تحویل نمی‌دهد و طراحی هم نباید چنین انتظاری بسازد.
2. هیچ ADR بر پایهٔ «KV موجود است» یا «حساب‌ها موازی‌اند» بنا نشد.
3. عدد ۹۱۵ به‌عنوان خط پایهٔ رگرسیون در CI (M03) تثبیت می‌شود.

## ۱۰. معیار پذیرش معماری

- هر قابلیت در یکی از سه سطح، دقیقاً یک مالک داشته باشد (بدون مالک دوگانه).
- هیچ مسیر داده‌ای بین ابر و موتور بدون idempotency key نباشد.
- هر ADR دارای اثر هزینه و ریسک عملیاتی باشد.
- با خاموش بودن PC، هیچ درخواست مشتری بی‌پاسخ نماند (پاسخ «در صف» معتبر است).
