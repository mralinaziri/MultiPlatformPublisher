# طرح معماری — «موتور هوشمند عضویت و توزیع ربات‌ها» (فاز ۱)

**تاریخ:** ۲۰۲۶-۱۲-۱۰ · **Branch:** `feat/mpp-audit-2026-12-10` · **Worktree:** `E:\Work\tg-audit-2026-12-10`
**Base:** `main` @ `56c14d2` + `147f23d` (گزارش فاز ۰) · **SCHEMA_VERSION فعلی:** ۳۱
**ورودی:** `docs/reports/mpp-audit-2026-12-10.md` و کد واقعی `mpp/`
**ماهیت این سند:** طرح و مستند. **هیچ فایل کد، مهاجرت، داده یا شاخه‌ای تغییر نکرد.** هیچ SQL اجرا نشد.

> قاعدهٔ این سند: هر ادعا با فایل/تابع/جدول واقعی ارجاع داده شده. هر عدد از فاز ۰ یا از کد آمده.
> چیزی که تأیید نشده، «تأییدنشده» علامت خورده.

---

## SUMMARY

- سیستم همکاری امروز **وجود دارد** اما **نیمی از حلقه باز است**: تأیید واقعی و تخصیص اتمی هست،
  ماتریس خالی است (`coop_group_bots` = ۰ سطر از ۱۳۹ گروه)، کنسول وب هیچ صفحه‌ای ندارد،
  و آزادسازی مأموریت منقضی فقط با درخواست داوطلب اجرا می‌شود.
- طرح پیشنهادی **موتور دوم نمی‌سازد**. همان `mpp/cooperation/` را کامل می‌کند:
  ۵ مهاجرت افزودنی (۳۲ تا ۳۶)، ۴ جدول تازه، ۹ ستون تازه، ۲ ماژول تازه (`matrix.py`, `scoring.py`)،
  ۶ پنل وب، ۱ زمان‌بند در `_maintenance_loop`.
- **مرز داده** پیشنهادی: `coop_groups` مرجع گروه‌های همکاری می‌ماند؛ `destinations.helper_pool`
  فقط «فهرست ورودی مالک» است و در سهمیهٔ مشتری هیچ اثری ندارد. (`customer_destinations` امروز ۰ سطر است.)
- **محدودیت واقعی و تعیین‌کننده:** `getChatMember` با `chat_id` عددی فقط وقتی جواب می‌دهد که ربات
  از قبل داخل گروه باشد؛ `t.me/+…` هم `chat_id` معتبر نیست. از ۱۳۹ گروه، فقط **۱۵** تا `invite_link`
  دارند (فاز ۰). بنابراین «گروه قابل‌بررسی» باید صریح مشخص شود، وگرنه مأموریت تکراری/بی‌فایده پخش می‌شود.
- **سه تست قرمز** `main` در فاز ۲ و ۷ بسته می‌شوند (نقشه در بند ۱۱).

---

## ۱) معماری فعلی در یک نگاه

### ۱.۱ جریان‌های امروز (همه از کد تأییدشده)

```
[کانال منبع] --getUpdates--> mpp/collectors/telegram_updates.py
        └─> mpp/collectors/source_collector.py ─> mpp/core/content_engine.py
              └─> mpp/core/routing_engine.py ─> publication_jobs ─> mpp/core/queue_manager.py
                    └─> mpp/core/scheduler.py ─> mpp/core/delivery_manager.py
                          └─> mpp/platforms/telegram_bot.py ─> destinations (142 سطر)

[مدیر] --بازوی UI--> کنسول وب (mpp/dashboard.py + mpp/dashboard_ui.py, :8765, 22 پنل)
                    └─> mpp/admin/desktop.py (PySide6/Tk panel, 6552 خط)
                    └─> ربات مدیر mpp/admin/bot.py
                    └─> زیرربات‌ها mpp/sub_bots.py

[همکاری]  mpp/cooperation/  ←  coop_groups(139) / coop_bots(7) / coop_group_bots(0)
              ↑ پنل دسکتاپ CooperationCenterPage (mpp/admin/desktop.py:5032)
              ↑ ربات مدیر: _cooperation_action (mpp/admin/bot.py:721)
              ↑ سیم‌کشی: mpp/app.py:309 (CooperationService), 310 (BotMembershipVerifier)
```

### ۱.۲ جای دقیق `cooperation` (تأییدشده)

| جزء | مکان | اندازه/وضعیت |
|---|---|---|
| مدل‌ها | `mpp/cooperation/models.py` | ۲۲۷ خط، ۶ جدول، مهاجرت ۲۹ (`_cooperation_migration`) |
| سرویس | `mpp/cooperation/service.py` | ۱۳۲۶ خط، **۴۰ متد** (`request_task`, `submit_done`, `owner_approve/reject`, `release_expired`, `stats`, `daily_report`…) |
| متن‌ها | `mpp/cooperation/texts.py` | ۳۵۸ خط، منوی `co:*` |
| تأیید | `mpp/cooperation/verifier.py` | `BotMembershipVerifier.verify_group` با `getChatMember` + `getMe` |
| پنل دسکتاپ | `mpp/admin/desktop.py:5032` | `CooperationCenterPage` |
| ربات | `mpp/admin/bot.py:721` | `_cooperation_action` |
| کنسول وب | — | **هیچ**: `grep -c coop mpp/dashboard.py` = ۰، `dashboard_ui.py` = ۰ |
| تست | `tests/test_cooperation_module.py` | ۲۰ تست، سبز (فاز ۰) |

### ۱.۳ جدول‌های واقعی که این قابلیت به آن‌ها دست می‌زند (schema 31، SQLite WAL)

- موجود و پر: `accounts`(۸) · `bots`(۷) · `destinations`(۱۴۲) · `customers`(۳) ·
  `subscription_plans`(۱۲) · `deliveries`(۷٬۳۷۱) · `audit_logs`(۳٬۴۰۸) · `settings`(۱۵)
- موجود و خالی: `coop_group_bots`(۰) · `coop_helpers`(۰) · `coop_tasks`(۰) · `customer_destinations`(۰)
- قدیمی (HELP-2026): `helpers`(۲) · `helper_tasks`(۱۰ — ۴ `assigned`, ۶ `bot_add_attempted`)
- `coop_groups`(۱۳۹: همه `waiting`, همه `source='helper_pool'`, ۱۵ با `invite_link`)
- `coop_bots`(۷: ۲ فعال، ۶ با `bot_user_id`)

### ۱.۴ شکاف‌ها نسبت به هدف مالک

| هدف | امروز | شکاف |
|---|---|---|
| «می‌داند وضعیت همهٔ ربات‌ها/گروه‌ها چیست» | ماتریس ۰ سطر؛ `destinations.health_status` همه `unverified`(۱۲۷) یا `pending_membership`(۱۵) | اسکن واقعی نیست |
| «مأموریت هوشمند» | `_free_group_ids` با `ORDER BY RANDOM()` | امتیاز/عدالت/اولویت نیست |
| «تأیید واقعی» | `verify_group` درست و محافظه‌کار (`unknown` هرگز موفق نیست) | رکورد تاریخی و `attempt_count` نیست |
| «گروه تا تأیید همه بلاک بماند» | `destinations.consecutive_failures`/`blocked_at` (مهاجرت ۳۱) در ارسال | به همکاری وصل نیست |
| «عضویت موجود دوباره مأموریت نشود» | `_missing_bots` وجود دارد ولی روی دادهٔ خالی | بدون اسکن، همه «ناقص» فرض می‌شوند |
| «آزادسازی خودکار» | فقط داخل `request_task` صدا زده می‌شود | زمان‌بند مستقل نیست |
| «گزارش کاربر = صف بررسی» | در نسخهٔ `main` دکمهٔ گزارش نیست؛ در working tree «قبول نمی‌کند» = حذف دائمی | جدول گزارش و state `needs_review` لازم است |
| «داشبورد با دادهٔ واقعی» | ۲۲ پنل، صفر پنل coop | ۶ صفحهٔ تازه |

---

## ۲) مدل دادهٔ نهایی (فقط متن SQL — اجرا نمی‌شود)

### ۲.۱ قواعد حاکم

1. **فقط افزودنی.** هیچ `DROP`/`DELETE`/`UPDATE` مخرب روی `destinations`, `helpers`,
   `helper_tasks`, `deliveries`, `customers` نیست.
2. هر مهاجرت با نگهبان idempotent نوشته می‌شود: `_has_table`, `_add_columns`,
   `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS` — همان الگوی موجود در
   `mpp/database/migrations.py` (`_add_columns` در خط ~۹۲۰، `_cooperation_migration` برای ۲۹).
3. `SCHEMA_VERSION` از ۳۱ به **۳۶** می‌رسد. `Database.init()` قبلش خودش بکاپ می‌گیرد (موجود).
4. هر مهاجرت یک تست «اجرای دوباره بی‌اثر» دارد.
5. مهاجرت «برگشت‌پذیر» به شکل `down` جدا نوشته نمی‌شود (SQLite `DROP COLUMN` پرخطر است)؛
   برگشت‌پذیری = بکاپ خودکار + نسخهٔ کد قبلی که ستون‌های تازه را نمی‌خواند.

### ۲.۲ مهاجرت ۳۲ — ستون‌های ماتریس و ربات

```sql
-- coop_group_bots: تاریخچه و خطای هر بررسی، به‌جای یک status خالی
ALTER TABLE coop_group_bots ADD COLUMN error_code VARCHAR(64);
ALTER TABLE coop_group_bots ADD COLUMN last_error VARCHAR(300);
ALTER TABLE coop_group_bots ADD COLUMN attempt_count INTEGER DEFAULT 0;
ALTER TABLE coop_group_bots ADD COLUMN first_seen_missing_at DATETIME;
ALTER TABLE coop_group_bots ADD COLUMN last_verified_at DATETIME;

-- coop_groups: اولویت/اهمیت/دشواری و نوع شناسه (برای getChatMember)
ALTER TABLE coop_groups ADD COLUMN priority INTEGER DEFAULT 0;        -- 0..100، مالک تعیین می‌کند
ALTER TABLE coop_groups ADD COLUMN difficulty INTEGER DEFAULT 1;      -- 1..5، دستی یا خودکار
ALTER TABLE coop_groups ADD COLUMN id_kind VARCHAR(16) DEFAULT '';    -- chat_id|username|invite|unknown
ALTER TABLE coop_groups ADD COLUMN last_checked_at DATETIME;
ALTER TABLE coop_groups ADD COLUMN next_check_at DATETIME;

-- coop_bots: سلامت توکن
ALTER TABLE coop_bots ADD COLUMN token_state VARCHAR(16) DEFAULT 'ok';   -- ok|invalid|unknown
ALTER TABLE coop_bots ADD COLUMN last_error_code VARCHAR(64);
ALTER TABLE coop_bots ADD COLUMN groups_verified INTEGER DEFAULT 0;      -- شمارندهٔ کش، بازسازشدنی

-- coop_tasks: قابل حسابرسی
ALTER TABLE coop_tasks ADD COLUMN score REAL;
ALTER TABLE coop_tasks ADD COLUMN released_at DATETIME;
ALTER TABLE coop_tasks ADD COLUMN release_reason VARCHAR(32);            -- expired|skipped|reported|owner

CREATE INDEX IF NOT EXISTS ix_coop_group_bots_pending
  ON coop_group_bots (status, checked_at);
CREATE INDEX IF NOT EXISTS ix_coop_groups_due
  ON coop_groups (enabled, next_check_at);
```

> این مهاجرت هم‌الگو با ۳۱ (`_destination_permission_guard`) است: `_add_columns` روی جدول موجود.

### ۲.۳ مهاجرت ۳۳ — تاریخچهٔ بررسی‌ها (`membership_checks`)

```sql
CREATE TABLE IF NOT EXISTS membership_checks (
  id            INTEGER PRIMARY KEY,
  group_id      INTEGER REFERENCES coop_groups(id) ON DELETE CASCADE,
  bot_id        INTEGER REFERENCES coop_bots(id) ON DELETE CASCADE,
  external_id   VARCHAR(256) NOT NULL,        -- عیناً چیزی که به API داده شد
  status        VARCHAR(16) NOT NULL,         -- verified|missing|unknown|denied|kicked|invalid
  source        VARCHAR(24) NOT NULL,         -- volunteer|scheduler|owner|update
  error_code    VARCHAR(64),
  error_text    VARCHAR(300),
  latency_ms    INTEGER,
  created_at    DATETIME NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_membership_checks_group
  ON membership_checks (group_id, created_at);
CREATE INDEX IF NOT EXISTS ix_membership_checks_bot
  ON membership_checks (bot_id, created_at);
```

نقش: بند ۳ مشخصات («رکورد هر بررسی: Bot ID، Chat ID، وضعیت، زمان، منبع، کد خطا»).
نگهداری: پاکسازی بعد از ۳۰ روز در همان حلقهٔ maintenance (سقف‌دار مثل `prune_max_deletions`).

### ۲.۴ مهاجرت ۳۴ — رویدادها و گزارش‌های همکار

```sql
CREATE TABLE IF NOT EXISTS membership_events (
  id          INTEGER PRIMARY KEY,
  kind        VARCHAR(32) NOT NULL,   -- bot_joined|bot_removed|bot_kicked|group_gone|
                                      -- flood_wait|token_invalid|link_broken|admin_denied|recovered
  group_id    INTEGER REFERENCES coop_groups(id) ON DELETE SET NULL,
  bot_id      INTEGER REFERENCES coop_bots(id) ON DELETE SET NULL,
  task_id     INTEGER REFERENCES coop_tasks(id) ON DELETE SET NULL,
  helper_id   INTEGER REFERENCES coop_helpers(id) ON DELETE SET NULL,
  detail_json TEXT NOT NULL DEFAULT '{}',
  actor       VARCHAR(64) NOT NULL DEFAULT 'system',
  created_at  DATETIME NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_membership_events_kind ON membership_events (kind, created_at);

CREATE TABLE IF NOT EXISTS collaboration_reports (
  id          INTEGER PRIMARY KEY,
  task_id     INTEGER REFERENCES coop_tasks(id) ON DELETE SET NULL,
  group_id    INTEGER REFERENCES coop_groups(id) ON DELETE CASCADE,
  helper_id   INTEGER REFERENCES coop_helpers(id) ON DELETE SET NULL,
  reason      VARCHAR(32) NOT NULL,   -- refuses_bots|bad_link|admin_denied|other
  note        VARCHAR(500) NOT NULL DEFAULT '',
  state       VARCHAR(16) NOT NULL DEFAULT 'open',   -- open|accepted|rejected
  reviewed_by VARCHAR(64) NOT NULL DEFAULT '',
  reviewed_at DATETIME,
  created_at  DATETIME NOT NULL,
  CONSTRAINT uq_report_task_reason UNIQUE (task_id, reason)
);
CREATE INDEX IF NOT EXISTS ix_reports_state ON collaboration_reports (state, created_at);
```

نقش: بند ۲ مشخصات — «گزارش مشکل: ثبت در دیتابیس، ورود به صف بررسی، نمایش به مدیر،
عدم تأیید خودکار گروه، امکان گرفتن مأموریت بعدی؛ گزارش کاربر گروه را دائماً غیرفعال نمی‌کند».
`UNIQUE(task_id, reason)` جلوی گزارش تکراری همان داوطلب برای همان گروه را می‌گیرد.

### ۲.۵ مهاجرت ۳۵ — امتیاز همکار

```sql
CREATE TABLE IF NOT EXISTS collaborator_scores (
  id             INTEGER PRIMARY KEY,
  helper_id      INTEGER NOT NULL UNIQUE REFERENCES coop_helpers(id) ON DELETE CASCADE,
  score          REAL    NOT NULL DEFAULT 0,
  level          INTEGER NOT NULL DEFAULT 1,
  completed      INTEGER NOT NULL DEFAULT 0,   -- فقط از task.status='completed'
  failed_reports INTEGER NOT NULL DEFAULT 0,
  avg_minutes    REAL    NOT NULL DEFAULT 0,
  fraud_flags    INTEGER NOT NULL DEFAULT 0,
  updated_at     DATETIME NOT NULL
);
```

قاعده: این جدول **فقط مشتق** است. اگر پاک شود، از `coop_tasks` + `collaboration_reports`
بازساختنی است. منبع حقیقت `coop_tasks.status` است، نه این جدول.

### ۲.۶ مهاجرت ۳۶ — تفکیک مرز داده (فقط اگر مالک «گزینهٔ C» را انتخاب کند)

```sql
-- پیش‌فرض پیشنهادی: اجرا نشود تا تصمیم مالک (بند ۱۲، مورد ۲)
ALTER TABLE destinations ADD COLUMN scope VARCHAR(16) DEFAULT 'operational';
   -- operational | customer | cooperation
CREATE INDEX IF NOT EXISTS ix_destinations_scope ON destinations (scope, enabled);
```

### ۲.۷ نقش `coop_group_bots` خالی — چگونه پر می‌شود

| مرحله | چه کسی | چه می‌نویسد |
|---|---|---|
| اسکن اولیه | `scan_due` (فاز ۲) | یک سطر برای هر (گروه، ربات فعال) با `status`, `checked_at`, `checked_by='scheduler'` |
| تأیید داوطلب | `submit_done` (موجود) | همان سطر UPDATE می‌شود: `verified`/`missing`/`unknown` + `verified_at` |
| حذف ربات | `my_chat_member` یا اسکن دوره‌ای | `verified` → `missing` + `membership_events(kind='bot_removed')` |
| ربات تازه | `sync_bots` (موجود) | هیچ سطری ساخته نمی‌شود؛ گروه خودکار «ناقص» می‌شود چون `_missing_bots` ربات تازه را ندارد |

نکتهٔ مهم طراحی: **`coop_group_bots` جدول وضعیت است، نه جدول حقیقت.** حقیقت = پاسخ آخر API.
اگر سطری نباشد یعنی «بررسی‌نشده» و `_missing_bots` آن را «ناقص» می‌شمارد. این رفتار خواستهٔ
مالک را برآورده می‌کند («عضویت موجود دوباره مأموریت نشود») **فقط پس از یک اسکن کامل**.

---

## ۳) مرز داده: سه گزینه با اثر واقعی

امروز سه مجموعهٔ جدا وجود دارد ولی با هم قاطی شده‌اند:

| مجموعه | جدول | شمارش | مالک داده |
|---|---|---|---|
| مقصدهای عملیاتی سیستم | `destinations` | ۱۴۲ (۱۳۱ فعال) | موتور فوروارد |
| گروه‌های متعلق به حساب مشتری | `customer_destinations` | **۰** | مشتری/سهمیه |
| گروه‌های کمپین همکاری | `coop_groups` | ۱۳۹ | ماژول همکاری |

تنها اتصال امروز: `destinations.helper_pool` (۱۳۹ سطر = ۱) و `sync_from_helper_pool`.

### گزینهٔ A — وضع فعلی را نگه دار (یک `destinations` با پرچم)

- مزیت: صفر مهاجرت، صفر ریسک برای فورواردر.
- عیب: یک گروه هم‌زمان «مقصد ارسال» و «گروه کمپین» است؛ حذف/غیرفعال‌کردن یکی روی دیگری اثر می‌گذارد.
- اثر بر سهمیه: **هیچ** (سهمیه از `customer_destinations` محاسبه می‌شود).

### گزینهٔ B — `coop_groups` مرجع مستقل، `helper_pool` فقط «ورودی» (پیشنهاد من)

- `coop_groups` تنها مرجع وضعیت همکاری است؛ `destinations.helper_pool` پرچم «در فهرست مالک هست».
- اسکن همکاری هیچ‌وقت `destinations.enabled` یا `health_status` را تغییر نمی‌دهد.
- اثر بر سهمیه: **هیچ**؛ گروه کمپین هرگز در `customer_destinations` نوشته نمی‌شود.
- هزینه: نگه‌داشتن دو ردیف برای یک گروه (id متفاوت، `external_id` یکی). یک تست یکتایی لازم است.
- **پیشنهاد من این است**: کمترین تغییر، صفر ریسک برای ارسال، و مالک دادهٔ روشن.

### گزینهٔ C — تفکیک سخت با ستون `scope` (مهاجرت ۳۶)

- `destinations.scope` سه‌حالته؛ همهٔ خواننده‌ها فیلتر می‌کنند؛ پنل «گروه‌ها» سه تب می‌گیرد.
- مزیت: گزارش‌های دقیق‌تر («چند گروه عملیاتی، چند گروه کمپین»).
- عیب: ۱۴۲ سطر باید backfill شوند؛ هر جا فراموش شود، ارسال قطع می‌شود. ریسک بالا برای acceptance #16.
- اثر بر سهمیه: هنوز هیچ، مگر اینکه در آینده `scope='customer'` جای `customer_destinations` بگیرد (پیشنهاد نمی‌شود).

**قاعدهٔ سخت پیشنهادی (هر گزینه‌ای که انتخاب شود):** هیچ گروهی که عضو `coop_groups` است،
به‌خاطر وضعیت همکاری از `destinations` حذف/غیرفعال نمی‌شود؛ و برعکس.

---

## ۴) موتور ماتریس و تأیید

### ۴.۱ چرا اسکن اولیه الزامی است

`verify_group(external_id, bots)` فقط `external_id` را به API می‌دهد. Telegram برای رباتی که
عضو گروه نیست پاسخ `400 chat not found` می‌دهد — این در کد به `missing` ترجمه شده است
(`_is_absent`, `verifier.py`). نتیجه:

- اگر `external_id` یک chat_id عددی باشد، **قبل از عضویت** قابل بررسی نیست؛
- اگر `@username` باشد، `getChatMember` با اینکه ربات عضو نیست هم قابل پرسیدن است (پاسخ `left`/`400`)؛
- `t.me/+hash` هرگز `chat_id` معتبر نیست → همیشه `unknown`.

امروز ۱۳۹ گروه از `helper_pool` آمده‌اند؛ ۱۵ تا `invite_link` دارند. `id_kind` (مهاجرت ۳۲)
این وضعیت را صریح می‌کند و از پخش مأموریت غیرقابل‌تأیید جلوگیری می‌کند.

### ۴.۲ الگوریتم محاسبهٔ ماتریس (فاز ۲)

```
scan_group(group_id, actor):
  1) bots = _active_bots()                     # موجود در service.py
  2) اگر group.id_kind == 'invite' یا خالی:   # غیرقابل‌بررسی
        ثبت membership_events(kind='link_broken')، group.status='needs_review'
        return {"checked":0,...}              # هیچ مأموریتی ساخته نمی‌شود
  3) results = verifier.verify_group(group.external_id, bots)
  4) برای هر نتیجه:
        upsert coop_group_bots (group_id, bot_id, status, checked_at, checked_by=actor,
              attempt_count += 1, error_code, last_error, first_seen_missing_at|last_verified_at)
        insert membership_checks (یک سطر برای هر ربات، همان status)
  5) group.last_checked_at = now ; group.next_check_at = now + check_interval_hours
  6) missing = تعداد status != 'verified'
     group.status = 'completed' اگر missing==0 و bots>0
                  = 'needs_review' اگر هیچ نتیجهٔ قطعی نبود (همه unknown)
                  = 'waiting' در غیر این صورت (اگر قبلاً assigned نبود)
  7) audit_logs: action='coop_group_scanned'
```

«قطعی» = `verified` یا `missing`/`kicked`. «نامشخص» = `unknown`/`denied` (خطای API، دسترسی).
گروهی که هیچ نتیجهٔ قطعی ندارد وارد صف مأموریت **نمی‌شود** (بند ۳ هدف: API error ≠ تأیید و ≠ رد).

### ۴.۳ batch check با رعایت rate limit (فاز ۲)

```
scan_due(limit=20, budget_per_minute=60):
  groups = coop_groups WHERE enabled=1 AND deleted_at IS NULL
           AND (next_check_at IS NULL OR next_check_at <= now)
           ORDER BY priority DESC, last_checked_at ASC LIMIT limit
  for group in groups:
      scan_group(group.id, actor='scheduler')
      sleep(60 / budget_per_minute)        # ~۱ ثانیه بین فراخوانی‌ها
      اگر exception با retry_after:         # RateLimited در telegram_bot.py:40
          backoff = retry_after + 1 ; ثبت membership_events(kind='flood_wait')
          break                            # چرخهٔ بعدی ادامه می‌دهد، هیچ‌چیز گم نمی‌شود
```

- بودجه در `coop.scan_budget_per_minute` (پیش‌فرض ۶۰) می‌آید، نه در کد ثابت.
- ۱۳۹ گروه × ۲ ربات فعال = **۲۷۸** فراخوانی؛ با ۶۰/دقیقه ≈ ۵ دقیقه. (محاسبه، نه اندازه‌گیری.)
- هیچ parallelism روی یک توکن نیست (`verifier.verify_group` حلقهٔ سری است — همان می‌ماند).

### ۴.۴ Health Checker دوره‌ای (فاز ۶، جای سیم‌کشی روشن)

- قلاب: `mpp/app.py:3074 _maintenance_loop` که هر **۶۰ ثانیه** بیدار می‌شود
  (`await self.scheduler._sleep_interruptible(60.0)`) و کارهای دوره‌ای را با
  `MaintenanceConfig.interval_seconds = 3600` انجام می‌دهد.
- افزودنی پیشنهادی: `await asyncio.to_thread(self.cooperation_health.tick)` بعد از `onboarding.verify_due`.
- `tick()` خودش فاصله‌اش را از `coop.health_interval_minutes` می‌خواند و `scan_due` را صدا می‌زند.
- اثر: مأموریت منقضی، گروه‌های `needs_review` قدیمی و ربات حذف‌شده بدون هیچ درخواست داوطلب دیده می‌شوند.

### ۴.۵ تشخیص حذف ربات و ساخت نیاز جدید

```
دو منبع:
  (الف) my_chat_member — امروز فقط لاگ می‌شود (mpp/collectors/telegram_updates.py:167, _log_membership)
        افزودنی: اگر status جدید left|kicked و chat با یک coop_group.external_id بخواند:
        coop_group_bots.status='missing'، membership_events(kind='bot_removed')،
        coop_groups.status='waiting' و در صورت نبود، سطر ماتریس ساخته شود.
  (ب) اسکن دوره‌ای: verified → missing  ⇒ همان رویداد "bot_removed".
مخرج مشترک: هر تغییر verified→missing گروه را «ناقص» می‌کند و نیاز تازه می‌سازد.
```

`my_chat_member` از دید رباتِ حذف‌شده می‌آید؛ اگر پولر همان ربات زنده باشد. این را
**تأییدنشده** می‌دانیم تا در فاز ۶ با یک حذف واقعی آزموده شود.

---

## ۵) موتور توزیع

### ۵.۱ امتیاز اولویت (فاز ۳)

برای هر گروه کاندید، امتیاز از جمع وزن‌دار:

| عامل | منبع واقعی | وزن پیش‌فرض (settings `coop.w_*`) | جهت |
|---|---|---|---|
| تعداد ربات ناقص | `COUNT(coop_group_bots.status!='verified')` + ربات‌های بدون سطر | ۳۰ | بیشتر = اولویت بالاتر |
| اهمیت گروه | `coop_groups.priority` | ۲۰ | بیشتر = بالاتر |
| دشواری کم | `coop_groups.difficulty` (۱..۵) | ۱۰ | کمتر = بالاتر |
| تازگی بررسی | `last_checked_at` | ۱۰ | قدیمی‌تر = بالاتر |
| احتمال تکراری‌بودن | تعداد `collaboration_reports(reason='refuses_bots', state='open'|'accepted')` | −۲۵ | بیشتر = پایین‌تر |
| زمان انتظار در صف | `created_at` | ۱۵ | قدیمی‌تر = بالاتر |
| سابقهٔ همکار روی این دشواری | `collaborator_scores.success_rate` | ۱۰ | بیشتر = بالاتر (فقط مرتب‌سازی داوطلب) |

`score = Σ (weight * normalized_factor)`، همهٔ وزن‌ها در `settings` قابل تغییر (بدون تغییر کد).
قرعهٔ تصادفی کوچک (`RANDOM() * jitter`) برای اینکه یک گروه همیشه اول نباشد.

### ۵.۲ تک‌مالکی (موجود، حفظ می‌شود)

ایندکس جزئی فعلی، مالکیت را در سطح دیتابیس تضمین می‌کند:

```sql
CREATE UNIQUE INDEX uq_coop_open_task_group ON coop_tasks (group_id)
WHERE status IN ('assigned','in_progress','needs_review');
```

`_assign` با `IntegrityError` → `continue` (امتحان گروه بعدی). همین می‌ماند. فقط ترتیب
کاندیدها از `ORDER BY RANDOM()` به `ORDER BY score DESC` تغییر می‌کند (فاز ۳).

### ۵.۳ عدالت بین داوطلبان (فاز ۳)

قبل از تخصیص:
- `open_tasks = COUNT(coop_tasks WHERE helper_id=? AND status IN (...))` — اگر `>= coop.max_open_tasks_per_helper` (پیش‌فرض ۲) → `{"state":"at_capacity"}` با پیام روشن.
- سقف روزانه: `COUNT(completed_tasks امروز) < coop.max_daily_tasks` (پیش‌فرض ۱۰).
- `coop_helpers.status='blocked'` → تخصیص نمی‌گیرد (موجود: `{"state":"blocked"}`).
- امتیاز همکار فقط **ترتیب** داوطلبان را تعیین می‌کند؛ هرگز عضویت را تأیید نمی‌کند.

### ۵.۴ انقضا و آزادسازی خودکار (فاز ۳، بحرانی)

امروز `release_expired()` فقط در `request_task` صدا زده می‌شود. افزودنی:

```
health.tick() هر coop.health_interval_minutes:
    released = service.release_expired()          # موجود، بدون تغییر منطق
    اگر released: log.info + membership_events(kind='recovered', count)
```

- `deadline_at` امروز از `task_timeout_minutes` (پیش‌فرض ۶۰) ساخته می‌شود؛ همان می‌ماند.
- آزادسازی: `status='expired'`, `released_at`, `release_reason='expired'`, گروه → `waiting`.
- **تکمیل‌شده دوباره نمایش داده نمی‌شود:** `_free_group_ids` فقط `waiting|failed` می‌گیرد و
  `NOT EXISTS` روی وظایف باز دارد؛ افزودنی: `AND g.completed_at IS NULL`.
- گروه `disabled`/`deleted_at` هرگز کاندید نمی‌شود (موجود).

---

## ۶) Intelligent Recovery — نقشهٔ خطا → رفتار (فاز ۶)

| وضعیت واقعی | تشخیص امروز | بررسی‌پذیر؟ | رفتار پیشنهادی | ضدسیاست؟ |
|---|---|---|---|---|
| ربات داخل گروه است | `creator/administrator/member` یا `restricted+is_member` → `verified` | ✅ | مأموریت بسته، `verified_at` ثبت، گروه کامل → `completed` | نه |
| ربات نیست | `left`/`kicked` → `missing` | ✅ | مأموریت ادامه می‌یابد، همان لینک دوباره | نه |
| ربات توسط مدیر حذف شده | گذار `verified→missing` | ✅ | `membership_events(bot_removed)`، گروه `waiting`، نیاز تازه | نه |
| گروه حذف/بی‌اعتبار | `400 chat not found` **وقتی ربات قبلاً عضو بود** | ✅ (با تاریخچه) | `group.status='failed'` فقط با `membership_checks` قبلیِ `verified`؛ در غیر این صورت `unknown` | نه |
| لینک نامعتبر (`t.me/+…`) | `id_kind='invite'` | ✅ (قبل از API) | `group.status='needs_review'` + صف «Error Center»؛ مأموریت پخش نمی‌شود | نه |
| دسترسی کافی نیست | `403`/`not enough rights` | ✅ | `needs_review`؛ در ماتریس `denied` | نه |
| Flood Wait | `RateLimited.retry_after` (`telegram_bot.py:40`) | ✅ | توقف همان چرخه، `next_check_at = now + retry_after`، رویداد `flood_wait` | نه |
| توکن نامعتبر | `401 Unauthorized` (`getMe` هم شکست) | ✅ | `coop_bots.token_state='invalid'`، اعلان مالک، توقف مأموریت همان ربات | نه |
| API در دسترس نیست | timeout/5xx | ✅ | `unknown`، بدون تغییر وضعیت، تلاش بعدی | نه |
| وضعیت نامشخص | هر چیز دیگر | ✅ | `unknown`؛ هرگز تأیید یا حذف نمی‌کند | نه |

**ممنوع صریح:** هیچ تلاشی برای دور زدن محدودیت ادمین گروه، ارسال خودکار پیام به ادمین گروه،
یا ساخت اکانت اضافی برای اضافه‌کردن ربات انجام نمی‌شود. `sendMessage` به گروه کمپین نداریم.

---

## ۷) UX

### ۷.۱ ربات (فاز ۴)

منوی موجود (`texts.welcome_view`): «شروع همکاری»، «وظایف من»، «وظایف تکمیل‌شده»، «راهنما»،
«ارتباط با مدیریت». کامل‌سازی مطابق بند ۲ مشخصات:

| دکمه | callback فعلی | وضعیت | کاری که باید اضافه شود |
|---|---|---|---|
| شروع همکاری | `co:start` | ✅ موجود | — |
| وظایف من | `co:tasks` | ✅ موجود | نمایش پیشرفت (`۲ از ۳ ربات تأیید شد`) |
| تاریخچه | `co:history` | ✅ موجود | + امتیاز و سطح از `collaborator_scores` |
| راهنما | `co:guide` | ✅ موجود | + توضیح «گزارش» و «چرا خودکار نیست» |
| ارتباط با مدیریت | `co:contact` | ✅ موجود | — |
| انجام شد، بررسی کن | `co:ok:<id>` | ✅ موجود | — |
| گروه بعدی | `co:next` | ✅ موجود | — |
| این گروه ربات نمی‌پذیرد | `co:reject:<id>` | فقط در working tree | `collaboration_reports(reason='refuses_bots')` + صف بررسی؛ **حذف دائمی ممنوع** |
| لینک گروه مشکل دارد | `co:badlink:<id>` (تازه) | ❌ | گزارش `bad_link`؛ گروه `needs_review`، از صف خارج |
| مدیر اجازهٔ افزودن نمی‌دهد | `co:denied:<id>` (تازه) | ❌ | گزارش `admin_denied`؛ گروه می‌ماند، داوطلب مأموریت بعدی می‌گیرد |
| رد کردن مأموریت | `co:skip:<id>` (تازه) | ❌ | `status='cancelled'`, `release_reason='skipped'`؛ گروه به نفر دیگر |
| تمام شد | `co:finish` | فقط در working tree | بستن جریان، آزادسازی کارهای باز |

هر دکمه = یک متد سرویس + یک outcome + یک تست. «دکمه بدون Backend ممنوع».

### ۷.۲ کنسول وب: ۶ صفحه ↔ endpoint ↔ جدول (فاز ۵)

کنسول امروز ۲۲ پنل و ۱۳ گروه منو دارد و payload از `_console_payload(app)` می‌آید
(کلیدها: `bots`, `api_credentials`, `tunnels`, `sessions`, `plans`, `customers`, `moderation_*`,
`helpers`, `helper_tasks`, `chains`, `audit`, `deliveries`, `gaps`, `links`, `unknown`,
`route_*`, `sub_bots`). رندر با توابع `renderX(d)` انجام می‌شود (`renderHelpers` در خط ۱۴۹۶).
**افزودنی:** یک کلید `coop` در همان payload + توابع `renderCoop*`.

| صفحه | پنل تازه | منبع داده (جدول) | endpoint/اکشن |
|---|---|---|---|
| **Bot Inventory** | `pane-coop-bots` | `coop_bots` + `bots` (has_token) | `GET /api/console` → `coop.bots` ; `POST /api/console/coop-bot-toggle`, `coop-bot-check` (`getMe`) |
| **Group Inventory** | `pane-coop-groups` | `coop_groups` + `coop_group_bots` + `collaboration_reports` | `coop.groups` (+فیلتر/جستجو در JS) ; `coop-group-add`, `coop-group-enable`, `coop-group-scan`, `coop-group-recycle` |
| **Membership Matrix** | `pane-coop-matrix` | `coop_group_bots` (+`membership_checks` برای tooltip) | `coop.matrix` با `?filter=missing|unknown|all` ; `coop-scan-due` |
| **Assignment Center** | `pane-coop-tasks` | `coop_tasks` + `coop_helpers` | `coop.tasks` (open/done/expired/review) ; `coop-release`, `coop-approve`, `coop-reject` |
| **Collaboration Analytics** | `pane-coop-analytics` | `coop_tasks`, `collaborator_scores`, `membership_events` | `coop.analytics` (روزانه/هفتگی) |
| **Error Center** | `pane-coop-errors` | `membership_events`, `collaboration_reports`, `coop_bots.last_error` | `coop.errors` ; `coop-report-decide` |

- گروه منوی موجود `g-collab` (که `pane-helpers` را باز می‌کند) شش آیتم تازه می‌گیرد ⇒ مجموع **۲۸ پنل**.
- صفحهٔ «همکاران HELP-2026» (`pane-helpers`) دست‌نخورده می‌ماند؛ حذف آن تصمیم مالک است (بند ۱۲).
- همهٔ اکشن‌ها مثل بقیه در `audit_logs` ثبت می‌شوند (مسیر موجود `_console_action`).
- هیچ توکنی در payload نیست؛ فقط `has_token` و `token_state` (مثل `credentials()` امروز).

---

## ۸) Credibility و ضدتقلب (فاز ۶)

### ۸.۱ امتیاز از نتیجهٔ تأییدشده (نه از کلیک)

| ورودی | منبع | اثر |
|---|---|---|
| مأموریت تأییدشده | `coop_tasks.status='completed'` (فقط از `submit_done` با `all_verified`) | +۱۰ |
| سرعت | `finished_at - assigned_at` نسبت به میانه | تا +۵ |
| گزارش درست (پذیرفته‌شده توسط مالک) | `collaboration_reports.state='accepted'` | +۳ |
| گزارش رد‌شده | `state='rejected'` | −۵ |
| مأموریت رهاشده | `status='cancelled'` با `release_reason='skipped'` | −۲ |
| تلاش غیرواقعی | `submit_done` مکرر بدون تغییر `coop_group_bots` | −۵ + `fraud_flags++` |

`level = 1 + min(5, score // 20)` — اعداد در `coop.score_*` قابل تغییر.
هیچ امتیازی از «تعداد کلیک» ساخته نمی‌شود؛ تنها ورودی مثبت، `verified` واقعی است.

### ۸.۲ ضدتقلب (همه سمت سرور)

1. **مالکیت وظیفه:** موجود — `submit_done` اگر `helper.telegram_user_id != user_id` خطا می‌دهد.
2. **rate limit تپ:** `coop.request_cooldown_seconds` (۳ ثانیه، موجود) + سقف روزانه (فاز ۳).
3. **تشخیص تکمیل جعلی:** مقایسهٔ `coop_group_bots` قبل/بعد؛ بدون تغییر واقعی → `fraud_flags`.
4. **گزارش تکراری:** `UNIQUE(task_id, reason)` در مهاجرت ۳۵.
5. **چند حساب هماهنگ:** مقایسهٔ `telegram_user_id` با `coop_events.actor` و IP نداریم (Bot API ندارد) → فقط الگوی زمانی؛ **تأییدنشده** که کافی باشد.
6. **بدون جمع‌آوری دادهٔ حساس:** فقط `telegram_user_id`, `username`, `full_name` که تلگرام می‌دهد.

---

## ۹) امنیت

| کنترل | وضعیت واقعی امروز | کاری که این طرح می‌کند |
|---|---|---|
| توکن ربات | `bots.token_ciphertext` با AES-256-GCM (`mpp/security/store.py:23-48`) | دست نمی‌زند |
| کلید | `data/keys/master.key` با هدر DPAPI (`mpp/security/dpapi.py`) | دست نمی‌زند |
| توکن در UI | فقط `<input type=password>` و `has_token` بولین | `coop` payload هم فقط `has_token`/`token_state` می‌دهد |
| توکن در لاگ | Redaction + `tests/test_redaction.py` | `verifier._safe_error` فقط `description` را می‌برد (موجود)؛ `membership_checks.error_text` سقف ۳۰۰ کاراکتر دارد و از همان تابع می‌آید |
| توکن در گزارش‌ها | — | `membership_checks.external_id` فقط chat id/username است، نه توکن |
| Audit | `audit_logs` (۳٬۴۰۸ سطر) + `_audit` در سرویس | هر اکشن تازه یک `audit_logs` + `coop_events` |
| اسکن | `scripts/security/scan_secrets.py` در pre-commit و CI | قبل از هر commit فاز ۲ به بعد اجرا می‌شود |

---

## ۱۰) پلن اجرا — فاز ۲ تا ۸

| فاز | فایل‌هایی که ساخته/تغییر می‌شود | تست‌ها | معیار پذیرش (قابل سنجش) |
|---|---|---|---|
| **۲ — داده و ماتریس** | `mpp/database/migrations.py` (+۵ مهاجرت), `mpp/cooperation/models.py`, `mpp/cooperation/matrix.py` (تازه), `mpp/cooperation/verifier.py` (id_kind), `mpp/app.py` (سیم‌کشی) | `tests/test_coop_migrations.py` (دوبار اجرا بی‌اثر + شمارش), `tests/test_coop_matrix.py` (Bot API جعلی) | `coop_group_bots` پس از `scan_due` روی ۱۳۹ گروه، ۰ سطر نمانده؛ عدد «ناقص واقعی» در `CURRENT_STATE.md` ثبت شود؛ `unknown` هیچ‌وقت `verified` نشود |
| **۳ — توزیع** | `mpp/cooperation/service.py` (`_free_group_ids`, `_assign`, `request_task`, `release_expired`), `mpp/cooperation/scoring.py` (تازه) | `tests/test_coop_distribution.py` | یک وظیفهٔ منقضی **بدون درخواست** داوطلب آزاد شود؛ دو درخواست هم‌زمان هرگز یک گروه نگیرند؛ گروه کامل تکرار نشود |
| **۴ — UX ربات** | `mpp/cooperation/texts.py`, `mpp/admin/bot.py` (`_cooperation_action` فقط), `mpp/cooperation/service.py` (`report_issue`) | `tests/test_coop_bot_flow.py` | هر ۵ دکمهٔ گزارش/رد یک outcome و یک رکورد `collaboration_reports` بسازد؛ «قبول نمی‌کند» گروه را دائمی حذف نکند |
| **۵ — کنسول وب** | `mpp/dashboard_ui.py` (۶ پنل), `mpp/dashboard.py` (`coop` در payload + ۱۲ اکشن) | `tests/test_dashboard_coop_panels.py` | ماتریس در `127.0.0.1:8765` با دادهٔ واقعی دیده شود؛ هر پنل کلید payload خودش را بخواند؛ `grep -c coop` صفر نباشد |
| **۶ — هوشمندی و Recovery** | `mpp/cooperation/health.py` (تازه), `mpp/app.py` (`_maintenance_loop`), `mpp/collectors/telegram_updates.py` (`my_chat_member` → coop), `mpp/cooperation/scoring.py` | `tests/test_coop_health.py`, `tests/test_coop_recovery.py` | حذف ربات واقعی ظرف یک چرخه تشخیص داده شود؛ `token_invalid` اعلان مالک؛ Flood Wait چرخه را قطع و بعد ادامه دهد |
| **۷ — Regression و اجرای واقعی** | `tests/test_delivery.py` (config جعلی), `docs/project-memory/*`, `CHANGELOG.md` | کل `pytest tests` | `0 failed`؛ یک چرخهٔ واقعی داوطلب → افزودن ربات → تأیید `getChatMember` دیده شود؛ فورواردر یک پیام واقعی بفرستد |
| **۸ — Final Audit** | فقط `docs/` | — | هر ادعای `CURRENT_STATE.md` با فایل/تست پشتیبانی شود؛ `VERIFIED` فقط برای چیز دیده‌شده |

**ترتیب و وابستگی:** ۲ → ۳ و ۴ (موازی) → ۵ → ۶ → ۷ → ۸. فاز ۲ بدون تصمیم مالک دربارهٔ
۱۹ فایل commit‌نشده شروع **نمی‌شود** (خطر دوباره‌کاری، بند ۱۲).

---

## ۱۱) ریسک‌ها و سه تست قرمز

| تست قرمز | ریشهٔ واقعی (از فاز ۰) | فاز | کار |
|---|---|---|---|
| `test_delivery.py::test_instagram_story_request_carries_the_staged_public_url` | `AttributeError: 'types.SimpleNamespace' object has no attribute 'maintenance'` در `delivery_manager.py:850`؛ تست config جعلی را با `destination_fail_limit` هم‌گام نکرده | **۲** | افزودن `maintenance=SimpleNamespace(destination_fail_limit=5)` به fixture تست. کد تولید دست نخورد |
| `test_join_governor_and_multiaccount.py::test_xlsx_…` | `ModuleNotFoundError: openpyxl` (وابستگی اختیاری `[excel]`) | **۲** | نصب `pip install -e ".[dev,excel]"` در venv؛ یا `pytest.importorskip("openpyxl")` در تست (تصمیم مالک، بند ۱۲) |
| `test_subscriber_onboarding.py::test_cli_status_…` | در اجرای دوباره سبز شد (`FF.`) ⇒ وابسته به ترتیب/وضعیت | **۷** | یافتن وابستگی به `settings`/`sys.modules` مشترک؛ ایزوله‌کردن fixture |

| ریسک | اثر | کاهش |
|---|---|---|
| ۱۲۴ گروه بدون `invite_link` | مأموریت بی‌فایده/تکراری | `id_kind` + `needs_review`؛ مأموریت فقط برای گروه با شناسهٔ قابل‌بررسی |
| اسکن اولیه ۲۷۸ فراخوانی API | Flood Wait | بودجهٔ ۶۰/دقیقه، backoff از `retry_after`، توقف نرم چرخه |
| جدول `coop_group_bots` بزرگ می‌شود (۱۳۹×۷) | حجم کم؛ ۹۷۳ سطر | ایندکس `(status, checked_at)` و نگهداری `membership_checks` ۳۰ روز |
| `my_chat_member` فقط از ربات پولر | حذف ربات بدون رویداد فوری | اسکن دوره‌ای به‌عنوان تور اطمینان |
| تغییر `_free_group_ids` | رگرسیون تخصیص | تست تخصیص هم‌زمان + ایندکس یکتای موجود |
| کنسول وب ۲۲ پنل در یک رشته HTML | ریسک شکستن کل صفحه | پنل تازه در انتهای فایل + تست رشته‌ای payload |
| ۱۹ فایل commit‌نشده | دو نسخهٔ موازی از `cooperation` | تصمیم مالک پیش از فاز ۲ |

---

## ۱۲) تصمیم‌های مالک (کوتاه)

| # | موضوع | گزینه‌ها | پیشنهاد من + دلیل |
|---|---|---|---|
| ۱ | ۱۹ فایل commit‌نشده روی `main` (شامل `finish_flow`/`reject` در `cooperation/service.py` +۱۷۹ خط) | (الف) اول commit روی `main`؛ (ب) ادغام در شاخهٔ فاز ۲؛ (ج) کنار گذاشتن | **(الف)**: همان کدی است که دکمهٔ «قبول نمی‌کند» و «تمام شد» را می‌سازد؛ فاز ۴ روی آن بنا می‌شود. تا commit نشود، هر تغییر تازه دوباره‌کاری است |
| ۲ | مرز دادهٔ ۱۳۹ گروه همکاری | A: وضع فعلی؛ B: `coop_groups` مستقل (پیشنهاد)؛ C: ستون `scope` | **B**: صفر مهاجرت، صفر ریسک برای ارسال، سهمیهٔ مشتری دست‌نخورده. C ریسک acceptance #16 دارد |
| ۳ | سیستم قدیمی `helpers`/`helper_tasks` (۲ داوطلب، ۱۰ وظیفه) | (الف) حذف؛ (ب) انجماد read-only؛ (ج) مهاجرت داده به `coop_*` | **(ب)**: تاریخچه می‌ماند، پنل باقی می‌ماند، سیستم تازه تنها مسیر فعال می‌شود |
| ۴ | پاداش واقعی همکار (تخفیف اشتراک/پول) | (الف) همین فاز؛ (ب) فاز ۶ فقط امتیاز؛ (ج) بعد از فاز ۷ | **(ب)**: اول باید تأیید و ضدتقلب درست کار کند، وگرنه پاداش به کلیک داده می‌شود |
| ۵ | `git push` | — | **نه** تا پایان فاز ۷؛ شاخهٔ محلی کافی است |
| ۶ | نصب `openpyxl` در venv | (الف) نصب `[excel]`؛ (ب) `importorskip` در تست | **(الف)**: تست باید رفتار واقعی export را بسنجد، نه پرش را |
| ۷ | pre-commit hook روی هر مسیر `reports/` | (الف) همین‌طور بماند و سند در `docs/reports` با `--no-verify`؛ (ب) استثنای `docs/reports/mpp-*.md` در hook؛ (ج) انتقال اسناد به `docs/audit/` | **(ب)** با بازبینی: سندهای بازبینی دادهٔ واقعی ندارند و باید در Git بمانند؛ `reports/` عملیاتی همان‌طور بسته بماند. این یکی تغییر سیاست امنیتی است و **فقط با تأیید شما** |

---

## پیوست: آنچه از کد تأیید شد

- `mpp/cooperation/service.py`: `DEFAULT_SETTINGS` (۴ کلید), ۴۰ متد, `_free_group_ids` با `ORDER BY RANDOM()`,
  `release_expired` بدون فراخوان مستقل, `submit_done` که `unknown` را `needs_review` می‌کند,
  `sync_from_helper_pool` که `external_id` را از `destinations` کپی می‌کند.
- `mpp/cooperation/verifier.py`: `PRESENT_STATUSES`, `_is_absent`, `_safe_error`.
- `mpp/database/migrations.py`: `SCHEMA_VERSION=31`, `MIGRATIONS` تا ۳۱, `_add_columns`, `_cooperation_migration` (۲۹).
- `mpp/dashboard.py`: `DashboardServer(:962)`, `_console_payload`, ۶۴ اکشن, کلیدهای payload.
- `mpp/dashboard_ui.py`: ۲۲ `pane-*`, ۱۳ `data-group`, `renderHelpers:1496`.
- `mpp/app.py`: `cooperation` در ۳۰۹, `_maintenance_loop` در ۳۰۷۴ با تیک ۶۰ ثانیه.
- `mpp/collectors/telegram_updates.py:167-215`: `my_chat_member` فقط لاگ می‌شود.
- `mpp/security/store.py`: `set_bot_token`/`get_bot_token` با ciphertext و AAD.
- `mpp/config.py`: `MaintenanceConfig` با `interval_seconds=3600`.

## تأییدنشده

- اینکه `my_chat_member` از ربات حذف‌شده در عمل برسد (نیاز به حذف واقعی در فاز ۶).
- اینکه ۱۳۹ گروه همگی هنوز وجود دارند (هیچ اسکنی انجام نشده؛ `coop_group_bots` = ۰).
- زمان واقعی اسکن ۱۳۹ گروه (فقط برآورد از بودجهٔ ۶۰ فراخوانی در دقیقه).
- رفتار تلگرام برای `getChatMember` با chat_id عددی گروهی که ربات هرگز عضو نبوده — بر پایهٔ
  مستند Bot API و پیام‌های خطای تست‌های موجود، نه یک آزمون واقعی امروز.
- ظاهر پنل‌های تازه (فقط ساختار داده و endpoint طراحی شده).
