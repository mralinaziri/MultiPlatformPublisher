# COOPERATION_ENGINE_DESIGN — موتور همکاری (Helper Engine)

**هدف:** توزیع گروه‌های ناتمام بین داوطلبان، به‌صورت **دستهٔ پنج‌تایی**، با
تأیید واقعی، بدون تکرار، بدون تکمیل کاذب و با کنترل کامل مالک.

**مبنای فعلی:** `mpp/cooperation/` (گروه، همکار، ربات، وظیفه، رویداد) با
`batch_size=1`. طراحی هدف، `batch=5` می‌خواهد و همان تضمین‌های اتمیک را حفظ می‌کند.

---

## ۱. موجودیت‌ها

| موجودیت | فیلدهای کلیدی |
|---|---|
| `coop_programs` | `id`, `name`, `bot_ids_json`, `batch_size=5`, `active` |
| `coop_groups` | `id`, `program_id`, `tenant_id`, `link`, `title_hash`, `state` |
| `coop_helpers` | `id`, `telegram_user_id UNIQUE`, `status`, `trust_level`, `stats` |
| `coop_bots` | `id`, `program_id`, `account_ref`/`username`, `active` |
| `coop_group_bots` | `group_id`, `bot_id`, `state` (`unknown|absent|present`), `checked_at`, UNIQUE |
| `coop_tasks` | `id`, `group_id`, `batch_id`, `helper_id`, `state`, `lease_until`, `attempts`, `last_error_class` |
| `coop_batches` | `id`, `helper_id`, `state`, `created_at`, `closed_at` |
| `coop_events` | `batch_id`, `task_id`, `kind`, `detail`, `at` |

قید حیاتی:

```sql
UNIQUE INDEX uq_coop_open_group ON coop_tasks(group_id)
WHERE state IN ('offered','claimed','in_progress','submitted','verifying');
```

یک گروه هم‌زمان فقط یک وظیفهٔ باز دارد؛ تخصیص دوباره در سطح DB رد می‌شود.

## ۲. چرخهٔ عمر وظیفه

```mermaid
stateDiagram-v2
  [*] --> offered: claim batch (5 groups, atomic)
  offered --> claimed: helper opens first link
  claimed --> in_progress: helper reports added
  in_progress --> submitted: "انجام شد" + evidence
  submitted --> verifying: verifier checks each bot (getChatMember)
  verifying --> completed: all required bots present
  verifying --> needs_review: unknown/timeout/no token
  needs_review --> completed: owner approves
  needs_review --> failed: owner rejects
  offered --> expired: timeout (lease)
  claimed --> expired: timeout
  in_progress --> expired: timeout
  expired --> queued: group returns to pool (new task row)
  failed --> queued: after fix / owner requeue
```

قواعد:

- **تکمیل کاذب ممنوع:** `completed` فقط با `group_bots.state='present'` برای همهٔ
  ربات‌های الزامی. خطای شبکه = `needs_review`، نه `completed` و نه `failed`.
- **lease:** هر batch `lease_until` دارد (پیش‌فرض ۶۰ دقیقه، تمدید با فعالیت).
- **expiry:** `verifying` منقضی نمی‌شود تا پاسخ داور برسد؛ فقط stateهای انسانی منقضی می‌شوند.
- **تکرار نگیرد:** پس از `expired`، همان گروه بلافاصله به همان همکار داده نمی‌شود
  (`exclude_helper_id` برای ۱ دور).

## ۳. تخصیص دستهٔ پنج‌تایی (اتمیک)

```sql
BEGIN;
WITH picked AS (
  SELECT id FROM coop_groups
  WHERE program_id=:p AND state='pending'
    AND id NOT IN (SELECT group_id FROM coop_tasks
                   WHERE state IN ('offered','claimed','in_progress','submitted','verifying'))
    AND id NOT IN (SELECT group_id FROM coop_tasks
                   WHERE helper_id=:h AND created_at > :cooldown)
  ORDER BY random() LIMIT :batch
)
INSERT INTO coop_tasks(group_id, batch_id, helper_id, state, lease_until)
SELECT id, :batch_id, :h, 'offered', :lease FROM picked
RETURNING id, group_id;
COMMIT;
```

- اگر کمتر از ۵ گروه آزاد باشد، همان تعداد داده می‌شود (با اعلام صریح).
- هم‌زمانی دو همکار: ایندکس جزئی یکی را رد می‌کند؛ کد دوباره تلاش می‌کند.

## ۴. تأیید عضویت

| ربات | روش | نتیجهٔ نامشخص |
|---|---|---|
| ربات با توکن ذخیره‌شده | `getChatMember` با توکن همان ربات | `needs_review` |
| ربات بدون توکن | `unknown` + درخواست افزودن توکن از مالک | `needs_review` |
| پاسخ `left/kicked` | `absent` | task در `in_progress` می‌ماند |
| پاسخ `member/administrator/creator` | `present` | ادامه |

تأیید هر ربات **جدا** ذخیره می‌شود (`coop_group_bots`)؛ یک ربات غایب کل گروه را
«ناتمام» نگه می‌دارد و پیام بعدی می‌گوید کدام ربات مانده است.

## ۵. شکست‌ها و طبقه‌بندی

| کد | معنا | اثر |
|---|---|---|
| `COOP_LINK_INVALID` | لینک منقضی/نامعتبر | `failed` → بازبینی مالک |
| `COOP_BOT_NOT_ADMIN` | ربات دسترسی ندارد | `failed` با راهنما |
| `COOP_MEMBER_UNKNOWN` | پاسخ نامشخص/بدون توکن | `needs_review` |
| `COOP_TIMEOUT` | مهلت تمام شد | `expired` → آزادسازی |
| `COOP_HELPER_LIMIT` | سقف وظیفهٔ همکار | رد درخواست، بدون ساخت وظیفه |

هیچ خطای موقتی به `failed` دائمی تبدیل نمی‌شود (همان سیاست `error_policy`).

## ۶. کنترل مالک

- مشاهدهٔ پیشرفت: گروه‌های `pending/verifying/completed/failed` به‌تفکیک برنامه.
- اقدام: تأیید/رد دستی، آزادسازی گروه، تعلیق همکار، افزودن/حذف ربات برنامه.
- Audit: هر اقدام با `actor`, `before/after`, `task_id`.
- هشدار: backlog گروه، همکار با نرخ شکست بالا، ربات بدون توکن.

## ۷. حریم خصوصی

- همکار فقط لینک گروه و نام ربات‌های الزامی را می‌بیند.
- هیچ نام/شماره/گروه مشتری در پیام همکار نیست.
- لینک‌ها یک‌بارمصرف/چرخشی در صورت لو رفتن (owner rotate).

## ۸. مدل داده در D1

`coop_*` در D1 (کنترل‌پلین) زندگی می‌کند، نه SQLite؛ چون همکاران از تلگرام و
بدون PC مالک عمل می‌کنند. Worker فقط شناسهٔ گروه/ربات را می‌خواند؛ توکن برای
`getChatMember` از cipher در D1 باز می‌شود.

## ۹. پذیرش

1. ۱۰ همکار هم‌زمان ۵ گروه بگیرند؛ هیچ گروهی دو بار داده نشود (تست هم‌زمانی).
2. ربات غایب → گروه `completed` نشود.
3. خطای شبکه → `needs_review`، نه `failed` دائمی.
4. `expired` → گروه به pool برگردد و به همان همکار فوراً داده نشود.
5. مالک بتواند یک وظیفه را دستی ببندد/آزاد کند.

ADR مرتبط: ADR-115.
