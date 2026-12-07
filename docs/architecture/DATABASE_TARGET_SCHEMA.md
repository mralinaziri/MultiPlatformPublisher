# DATABASE_TARGET_SCHEMA — معماری دادهٔ هدف

**دو پایگاه داده، دو مالک، یک قرارداد همگامی.**

| پایگاه | محل | مالک داده | چرا |
|---|---|---|---|
| **D1** (`MPP_DB`) | Cloudflare | هویت، مشتری، پلن، اعتبار، سهمیه، Job، گروه/همکاری، رخدادها | ۲۴/۷، دسترسی از لبه، Time Travel |
| **SQLite** (`data/mpp.db`) | Windows Worker | پیام/رسانه، Session، تلاش تحویل، صف اجرایی محلی | حجم، فایل، Telethon، آفلاین |

هیچ SQLite مشترکی بین چند ماشین به اشتراک گذاشته نمی‌شود (ADR-106).

---

## ۱. مدل هویتی و چندمستأجری (D1)

```sql
tenants(id PK, code UNIQUE, name, status, created_at, rev)
users(id PK, tenant_id FK, telegram_user_id, role, status, rev,
      UNIQUE(tenant_id, telegram_user_id))
bots(id PK, tenant_id FK, account_ref, username, status, token_cipher,
     webhook_secret_cipher, rev, UNIQUE(tenant_id, username))
subscription_plans(id PK, code UNIQUE, name, group_limit, duration_days,
                   price_toman, daily_quota, active, rev)
subscriptions(id PK, tenant_id FK, plan_code, starts_at, expires_at,
              group_limit_snapshot, status, rev)
credit_ledger(id PK, tenant_id FK, delta_toman, reason, ref, created_at,
              idem_key UNIQUE)           -- append-only
quota_usage(id PK, tenant_id FK, period_key, daily_key, period_used,
            daily_used, rev, UNIQUE(tenant_id, period_key, daily_key))
```

قواعد:

- `credit_ledger` فقط append؛ موجودی = جمع `delta_toman` (یا snapshot در `tenants`
  که با trigger/کد به‌روز می‌شود).
- `quota_usage` با `UPDATE ... WHERE used < limit` اتمیک مصرف می‌کند؛ شرط در SQL،
  نه در کد دو مرحله‌ای.
- هیچ توکنی در جدول بدون رمزنگاری نیست (`*_cipher`).

## ۲. صف و Job (D1)

```sql
jobs(id PK, tenant_id, bot_id, kind, idem_key UNIQUE, payload_json,
     state, priority, attempts, max_attempts,
     lease_worker, lease_until, affinity_account,
     last_error_code, last_error_class, created_at, updated_at, rev)
job_attempts(id PK, job_id FK, attempt_key UNIQUE, worker_id,
             status, remote_id, error_code, started_at, finished_at)
engines(id PK, engine_id UNIQUE, name, capabilities_json, version,
        last_seen_at, state)
account_leases(account_ref PK, engine_id, lease_until)
telegram_updates(id PK, bot_id, update_id, payload_hash,
                 received_at, UNIQUE(bot_id, update_id))
engine_events(id PK, engine_id, kind, severity, detail, at)
webhook_registrations(bot_id PK, url, secret_ref, registered_at, state)
```

`claim`:

```sql
UPDATE jobs SET state='leased', lease_worker=?, lease_until=?, updated_at=?
WHERE id = (SELECT id FROM jobs
            WHERE state='queued' AND kind IN (...)
              AND (affinity_account IS NULL OR affinity_account IN (...))
            ORDER BY priority DESC, created_at ASC LIMIT 1)
RETURNING *;
```

`attempt_key = job_id + ":" + attempt_no` یکتاست؛ نتیجهٔ تکراری بی‌اثر است.

## ۳. گروه، مقصد و همکاری (D1)

```sql
groups(id PK, tenant_id, platform, external_id, title, status,
       assigned_bot_id, rev, UNIQUE(platform, external_id))
group_bots(group_id FK, bot_id FK, membership_state, checked_at,
           UNIQUE(group_id, bot_id))     -- وضعیت هر ربات در هر گروه
coop_programs(id PK, name, active)
coop_tasks(id PK, program_id, group_id FK, batch_id, state,
           helper_id, lease_until, attempts, last_error_class,
           created_at, updated_at)
coop_helpers(id PK, telegram_user_id UNIQUE, name, status, trust_level)
coop_batches(id PK, helper_id, state, created_at, closed_at)
UNIQUE INDEX uq_coop_open_group ON coop_tasks(group_id)
  WHERE state IN ('offered','claimed','in_progress','submitted','verifying');
```

## ۴. SQLite (Worker) — تغییرات نسبت به امروز

| جدول | تغییر | دلیل |
|---|---|---|
| `outbox_events` | **جدید** | ارسال تضمینی نتیجه به ابر (at-least-once + idem) |
| `inbox_cursors` | **جدید** | آخرین cursor همگامی |
| `worker_jobs` | **جدید** (اختیاری) | cache محلی Job تازه برای اجرای آفلاین |
| `deliveries`, `delivery_attempts` | حفظ | تاریخچهٔ اجرا |
| `messages`, `media_assets` | حفظ | محتوا |
| `customers`, `credit_transactions` | **فقط خواندن** (آینهٔ D1) | جلوگیری از دو منبع |
| `sessions`/فایل Session | حفظ | Telethon |

مهاجرت SQLite: v31 به بعد فقط افزایشی (جدول/ایندکس)؛ هیچ ستون حذف نمی‌شود.

## ۵. مرز تراکنش

| عملیات | تراکنش |
|---|---|
| enqueue در Cloud | `INSERT jobs` + `credit/quota check` در یک batch D1 |
| claim | یک `UPDATE ... RETURNING` |
| result | `INSERT job_attempts` + `UPDATE jobs` + `INSERT outbox` (D1) |
| تحویل محلی | `claim` + `finish` در دو تراکنش کوتاه؛ هیچ تراکنش باز در حین شبکه (ADR-003 فعلی) |
| همکاری | claim با ایندکس جزئی؛ تکمیل با `UPDATE ... WHERE state='verifying'` |

## ۶. ایندکس‌ها و قیدهای الزامی (خلاصه)

| قید | چرا |
|---|---|
| `jobs(idem_key) UNIQUE` | ضد Job تکراری |
| `job_attempts(attempt_key) UNIQUE` | ضد ثبت دوبارهٔ نتیجه |
| `telegram_updates(bot_id, update_id) UNIQUE` | ضد پردازش دوبارهٔ update |
| `groups(platform, external_id) UNIQUE` | ضد گروه تکراری |
| `group_bots(group_id, bot_id) UNIQUE` | وضعیت تک‌ربات |
| `uq_coop_open_group` (partial) | ضد تخصیص دو همکار به یک گروه |
| `users(tenant_id, telegram_user_id) UNIQUE` | هویت یکتا در مستأجر |
| `credit_ledger(idem_key) UNIQUE` | ضد شارژ دوباره |
| `quota_usage(tenant_id, period_key, daily_key) UNIQUE` | شمارندهٔ یکتا |

## ۷. مهاجرت و نسخه‌بندی

| لایه | روش |
|---|---|
| D1 | `cloud/migrations/NNNN_*.sql`، فقط افزایشی، اجرا در deploy |
| SQLite | `mpp/database/migrations.py` نسخه‌دار (v31+) |
| همگامی schema | `schema_version` در `settings` D1 و SQLite؛ ناسازگاری = توقف claim |
| سازگاری عقب‌رو | Cloud باید با Worker یک نسخه عقب‌تر هم کار کند (feature gate) |

**قاعده:** هیچ مهاجرت مخرب (DROP/RENAME) بدون دو نسخه فاصله و بکاپ تأییدشده.

## ۸. پشتیبان‌گیری و بازیابی

| داده | روش | RPO/RTO هدف |
|---|---|---|
| D1 | Time Travel (۷ روز Free / ۳۰ روز Paid) + export روزانه به R2 | RPO ۲۴h، RTO ۱h |
| SQLite | بکاپ رمزنگاری‌شدهٔ زمان‌بندی‌شده + کپی offsite (فاز ۵) | RPO ۲۴h، RTO ۲h |
| کلیدها | escrow جدا از داده (DPAPI + کلید بازیابی) | — |
| Session | غیرقابل‌انتقال بین ماشین‌ها؛ رویهٔ `mpp auth` | — |

## ۹. رمزنگاری

- ابر: توکن‌ها/secretها با AES-GCM و کلید `TOKEN_KEY` (Workers Secret)؛ کلید هرگز
  در D1 نیست.
- محلی: `security/` فعلی (AES-GCM + DPAPI + AAD) حفظ می‌شود.
- PII (شماره/نام/آدرس) در D1: حداقل‌سازی + ماسک در گزارش‌ها؛ فاز ۵: رمزنگاری
  فیلد-level اختیاری.
- SQLite محلی: رمزنگاری at-rest با SQLCipher در فاز ۵ (یا BitLocker به‌عنوان
  حداقل فوری).

## ۱۰. تصمیم‌های باز

- `OPEN-1`: مهاجرت D1 به Postgres/Hyperdrive در چه آستانه‌ای؟
- `OPEN-2`: آیا رسانه‌ها به R2 منتقل شوند (اشتراک بین Workerها)؟
- `OPEN-3`: مدل چندمشتری برای Session شخصی (فعلاً مالک‌محور).
