# CLOUD_DESKTOP_COMMUNICATION — قرارداد ارتباط ابر و موتور

**هدف:** یک قرارداد پایدار، امضاشده، idempotent و قابل‌بازیابی بین Worker (Cloud)
و Execution Worker (Windows/هر میزبان) + کانال مدیریتی دسکتاپ.

---

## ۱. سه کانال جدا

| کانال | مصرف‌کننده | احراز هویت | دادهٔ مجاز |
|---|---|---|---|
| **Engine API** `/engine/*` | Execution Worker | HMAC-SHA256 + timestamp | job، وضعیت، متریک؛ **هیچ Secret تلگرام** |
| **Admin API** `/api/admin/*` | Desktop | Bearer `ADMIN_TOKEN` + IP allowlist اختیاری | مشتری، پلن، ربات (بدون توکن)، گزارش |
| **Webhook** `/tg/<botkey>/webhook` | Telegram | `X-Telegram-Bot-Api-Secret-Token` (الزامی در هدف) | update تلگرام |

هر کانال مسیر، کلید و rate limit مستقل دارد؛ افشای یکی به دیگری دسترسی نمی‌دهد.

## ۲. امضای درخواست (Engine)

```text
canonical = METHOD + "\n" + PATH + "\n" + timestamp + "\n" + sha256(body)
signature = HMAC_SHA256(ENGINE_SHARED_SECRET, canonical)
headers: X-MPP-Engine, X-MPP-Timestamp, X-MPP-Signature
```

قواعد:

- اختلاف timestamp بیش از **۳۰۰ ثانیه** رد می‌شود.
- مقایسهٔ امضا **زمان‌ثابت**.
- `request_id` یکتا برای هر عملیات؛ Worker نتیجه را با همان id تکرار می‌کند.
- response هم امضا می‌شود (اختیاری فاز ۲) تا Worker پاسخ جعلی نپذیرد.

## ۳. Endpointها

| متد | مسیر | بدنه | پاسخ |
|---|---|---|---|
| POST | `/engine/heartbeat` | `{engine_id, version, capabilities[], load, at}` | `{ok, server_time, config_version}` |
| POST | `/engine/sync` | `{since_cursor, digests{customers,bots,plans}}` | `{changes[], cursor, webhook_actions[]}` |
| POST | `/engine/claim` | `{engine_id, capabilities[], limit, lease_seconds}` | `{jobs[], lease_until}` |
| POST | `/engine/lease` | `{job_id, extend_seconds}` | `{ok, lease_until}` |
| POST | `/engine/result` | `{job_id, attempt_key, status, remote_id?, error_code?, detail?}` | `{ok, duplicate?}` |
| POST | `/engine/events` | `{kind, severity, detail, at}` | `{ok}` |

`claim` باید **اتمیک** باشد: `UPDATE jobs SET state='leased', worker=? WHERE state='queued' ... RETURNING`؛
همان الگوی `CLAIM_SQL` فعلی، منتقل‌شده به D1.

## ۴. چرخهٔ Job

```mermaid
stateDiagram-v2
  [*] --> queued: cloud validates subscription/quota
  queued --> leased: claim (lease_until)
  leased --> running: worker starts
  running --> done: result published
  running --> failed: permanent error
  running --> needs_review: ambiguous / permission / moderation
  leased --> queued: lease expired (cron) — no send assumed
  leaked --> unknown: worker crashed after claim past grace
  unknown --> needs_review: manual decision
  needs_review --> queued: owner requeues after fix
```

**قاعدهٔ طلایی:** lease منقضی هرگز به‌معنای «ارسال نشده» نیست؛ قبل از requeue
خودکار باید وضعیت `unknown` شود (همان سیاست `INTERRUPTED_BY_RESTART` فعلی).

## ۵. همگامی داده (بدون overwrite کور)

| جهت | داده | روش |
|---|---|---|
| Cloud → Worker | پلن، مشتری (خلاصه)، ربات‌ها، گروه‌های مجاز، پیکربندی | cursor + `rev` + digest |
| Worker → Cloud | نتیجهٔ Job، تلاش، membership، وضعیت سلامت | append-only events |
| هر دو | شمارندهٔ سهمیه/اعتبار | **فقط Cloud**؛ Worker فقط می‌خواند |

قواعد ضدتعارض:

1. هر رکورد `rev` (integer) و `updated_at` دارد؛ برنده بالاترین `rev` است، نه ساعت.
2. حذف = tombstone با `deleted_at` و `rev` جدید.
3. Worker محلی هرگز پلن/اعتبار را «اصلاح» نمی‌کند؛ فقط مصرف را گزارش می‌دهد.
4. `sync` کاملاً idempotent است؛ تکرار یک cursor همان تغییرات را می‌دهد.
5. اختلاف digest = full reconciliation (نه overwrite).

## ۶. وقتی PC خاموش است / برمی‌گردد

| رویداد | رفتار |
|---|---|
| PC خاموش | Jobها در D1 `queued` می‌مانند؛ Cron صف را پایش و رویداد ثبت می‌کند؛ مشتری پاسخ «در صف» می‌گیرد |
| PC روشن | `heartbeat` → `sync` → `claim`؛ ترتیب مهم است تا پیکربندی تازه قبل از job بیاید |
| قطع اینترنت موقت | heartbeat شکست می‌خورد؛ worker با backoff نمایی (۵s..۵min) تلاش می‌کند؛ هیچ job دور ریخته نمی‌شود |
| اینترنت برگشت | اولین heartbeat موفق `config_version` را مقایسه و در صورت اختلاف sync می‌کند |
| تعویض Worker | jobهای lease‌شدهٔ worker قدیم پس از انقضای lease به `unknown` می‌روند؛ Worker جدید فقط `queued` می‌گیرد |

## ۷. چند Worker (آینده)

- `engine_id` پایدار + `capabilities` (مثلاً `telegram_bot`, `telethon`, `media`, `stories`).
- `claim` بر اساس capability و tenant فیلتر می‌شود؛ Job فقط به Worker واجد شرط می‌رسد.
- Job حساس به Session (join/add-bot) با `affinity=account_id` قفل می‌شود تا فقط
  Worker مالک آن Session آن را بگیرد.
- هیچ دو Worker نباید یک `account_id` را هم‌زمان ارسال کنند؛ قفل در D1
  (`account_leases`) با TTL و تمدید.

## ۸. خطاها و retry

| وضعیت | تلاش مجدد | توضیح |
|---|---|---|
| 5xx / شبکه | بله، backoff نمایی + jitter | حداکثر ۵ بار در هر ۱۵ دقیقه |
| 401/403 | خیر | کلید/امضا اشتباه؛ رویداد امنیتی |
| 409 (duplicate result) | خیر | idempotent؛ موفق تلقی می‌شود |
| 429 | بله، با `Retry-After` | rate limit لبه |
| lease از دست رفته | نتیجهٔ دیررس پذیرفته نمی‌شود اگر `attempt_key` قدیمی باشد | از دوباره‌شماری جلوگیری می‌کند |

## ۹. کانال مدیریتی دسکتاپ

- Desktop برای دادهٔ تجاری از Admin API می‌خواند؛ برای صف/تلاش‌ها از SQLite محلی.
- نوشتن از دسکتاپ (مثلاً تغییر پلن) به Admin API می‌رود و `rev` می‌سازد؛
  سپس Workerها در sync بعدی می‌بینند.
- Desktop هرگز `ENGINE_SHARED_SECRET` را ندارد؛ فقط `ADMIN_TOKEN`.

## ۱۰. ADRهای مرتبط

ADR-102 (D1 منبع حقیقت)، ADR-103 (پروتکل)، ADR-107 (همگامی)، ADR-110 (امنیت).
