# DATABASE_AUDIT — ممیزی پایگاه داده و یکپارچگی داده

**فناوری:** SQLite (WAL) · **اسکیما:** v30 · **مدل‌ها:** `mpp/database/models.py` (1019 خط، ۶۵ کلاس)
**مهاجرت‌ها:** `mpp/database/migrations.py` (924 خط) · **فایل زنده:** `data/mpp.db`

هیچ نوشتنی روی دیتابیس انجام نشد؛ همهٔ آمار با `sqlite3` در حالت `mode=ro` خوانده شد.

---

## ۱. جدول‌ها (۶۶ جدول زنده)

| گروه | جدول‌ها |
|---|---|
| محتوا | `sources`, `messages`, `media_assets`, `message_media`, `formatter_rules` |
| انتشار | `destinations`, `publication_runs`, `publication_jobs`, `deliveries`, `delivery_attempts` |
| مسیر | `publish_routes`, `route_destinations` |
| حساب/ربات | `accounts`, `api_credentials`, `bots`, `bot_admins`, `sub_bot_configs`, `platform_connections`, `account_rate_limits` |
| مشتری | `customers`, `credit_transactions`, `subscription_plans`, `payment_receipts`, `subscriber_onboarding`, `customer_destinations` |
| همکاری | `coop_groups`, `coop_helpers`, `coop_bots`, `coop_group_bots`, `coop_tasks`, `coop_events` |
| کمک/لینک/مخاطب | `helpers`, `helper_tasks`, `links`, `link_memberships`, `contacts`, `contact_sources` |
| تکرار/مدیریت محتوا | `repetition_chains`, `repetition_messages`, `moderation_rules`, `moderation_events` |
| زیرساخت | `schema_migrations`, `settings`, `audit_logs`, `backups`, `metrics`, `telegram_updates`, `source_checkpoints`, `source_gaps`, `processed_cloud_jobs`, `tunnel_profiles` |
| هاب | جدول‌های `hub_*` (از `mpp/hub/models.py` که در مهاجرت v29 ثبت می‌شوند) |

## ۲. کلیدها، یکتایی و ایندکس‌ها (نمونه‌های مهم)

| قید | جدول | اثر |
|---|---|---|
| `uq_source_platform_external` | `sources` | منبع تکراری ممکن نیست |
| `uq_message_source_external` | `messages` | **ضد جمع‌آوری دوبارهٔ همان پست** |
| `uq_message_media_position` | `message_media` | ترتیب رسانه پایدار |
| `uq_destination_platform_external` | `destinations` | مقصد تکراری ممکن نیست |
| `uq_delivery (job,destination,operation)` | `deliveries` | **ضد ارسال دوبارهٔ یک عملیات** |
| `ix_job_status_created` | `publication_jobs` | claim سریع صف |
| `ix_delivery_status` | `deliveries` | شمارش/claim صف |
| `uq_customer_code` | `customers` | شناسهٔ یکتای مشتری |
| `uq_subscription_plan_code` | `subscription_plans` | پلن یکتا |
| `uq_customer_destination` | `customer_destinations` | یک گروه دو بار به یک مشتری وصل نمی‌شود |
| `uq_onboarding_customer` | `subscriber_onboarding` | یک ردیف به‌ازای مشتری |
| `uq_bot_admin (account,user)` | `bot_admins` | ادمین تکراری |
| `uq_helper_telegram_id` | `helpers` | همکار تکراری |
| `uq_helper_task (helper,destination)` | `helper_tasks` | وظیفهٔ تکراری |
| `uq_coop_open_task_group` (جزئی) | `coop_tasks` | **تخصیص اتمیک گروه باز** (طراحی ADR-008) |
| `uq_link_account` | `link_memberships` | عضویت تکراری |
| `uq_api_credential_label` | `api_credentials` | برچسب اعتبارنامه یکتا |

`PRAGMA foreign_keys=ON` در `mpp/database/connection.py` فعال است، پس FKها واقعاً
اجرا می‌شوند (نه فقط تزئینی).

## ۳. آمار واقعی (در زمان ممیزی)

| جدول | تعداد |
|---|---|
| destinations | ۱۵۷ |
| coop_groups | ۱۵۴ |
| customers | ۱ |
| accounts | ۴ (bots: ۳) |
| deliveries | ۱۳۹ |
| delivery_attempts | ۴ |
| messages | ۶ |
| sources | ۳ |
| subscription_plans | ۱۲ |
| audit_logs | ۱۸۳ |
| schema_migrations | ۳۰ |
| حجم DB | ~۱٫۰ مگابایت |

**تحلیل:** تعداد `delivery_attempts` (۴) در برابر `deliveries` (۱۳۹) نشان می‌دهد
بیشتر تحویل‌ها هرگز claim نشده‌اند (حالت pending/غیرفعال). این با «اجرای واقعی
محدود» سازگار است، نه با باگ.

## ۴. یکپارچگی و ریسک‌ها

| # | موضوع | شاهد | اثر | شدت |
|---|---|---|---|---|
| D-1 | SQLite تک‌نویسنده با چند فرایند (run، GUI، dashboard، Studio) | `connection.py`, `busy_timeout=10000` | قفل موقت/کندی زیر بار نوشتن هم‌زمان | متوسط |
| D-2 | `deliveries.updated_at` مبنای lease است | `reap_stale_claims` | اگر ساعت سیستم عقب برود، claimهای تازه هم کهنه دیده می‌شوند | کم |
| D-3 | بکاپ رمزنگاری‌شده به کلید DPAPI همان ماشین گره خورده | `security/crypto.py`, ADR-002 | بازیابی روی ماشین دیگر بدون `key-import` ممکن نیست | بالا (قابل قبول با رویه) |
| D-4 | هیچ offsite/دور از ماشین برای `data/mpp.db` وجود ندارد | `.gitignore`, `backup/` | از دست رفتن کل مشتریان در خرابی دیسک | **بالا** |
| D-5 | مهاجرت‌ها فقط به جلو (v1→v30) و بدون downgrade | `migrations.py` | بازگشت نسخه بدون بکاپ ممکن نیست | متوسط |
| D-6 | `data/` در git نیست (درست) ولی هیچ آزمون بازیابی خودکار در CI نیست | `.github/workflows/ci.yml` | مهاجرت خراب فقط در ماشین مالک دیده می‌شود | متوسط |
| D-7 | جدول‌های `coop_*` و `helper_pool` دادهٔ موازی دارند | `cooperation_seed_from_pool` | دو منبع برای «گروه کمکی»؛ حذف یکی، دیگری را تغییر نمی‌دهد | کم (عمدی) |
| D-8 | FK `deliveries.destination_id` بدون `ondelete` | `models.py` §510 | حذف مقصد با تاریخچه، توسط FK مسدود می‌شود (fail-safe) | کم |

## ۵. تاریخچهٔ مهاجرت

`SCHEMA_VERSION = 30`. مهاجرت‌های مهم:

- v6 `customer_credit_accounts`, v7 `customer_reminder_date` (مشتری/اعتبار)
- v26/27 (صف/مسیر/آلبوم — نام‌ها از کد)
- v29 `cooperation_module` + ثبت جدول‌های `hub_*`
- v30 `processed_cloud_jobs` (کار هیبرید/ابر — commit `b7a60a0`)

هر مهاجرت با `SchemaMigration` ثبت می‌شود و تکرارپذیر است (idempotent-guarded).
اجرای مهاجرت روی **کپی** دیتابیس در کارهای قبلی تأیید شده است؛ روی DB زنده در این
میسیون هیچ اجرایی انجام نشد.

## ۶. ریسک از دست رفتن اطلاعات مشتری در بازسازی

1. **داده** فقط در `data/mpp.db` + بکاپ‌های رمزنگاری‌شده محلی است.
2. **کلید** در `master.key`/DPAPI است و در بکاپ نیست (عمدی برای امنیت؛ ADR-002).
3. اگر بازسازی، اسکیمای تازه بسازد بدون اجرای مهاجرت‌های v1..v30، دادهٔ
   `customers/credit_transactions/payment_receipts` **از دست می‌رود**.
4. هیچ لایهٔ export قابل‌خواندن (CSV/JSON) برای مشتریان در کد پیدا نشد؛ فقط
   گزارش HTML اجرایی (`Export executive report`) و CLIهای خواندنی.
5. نتیجه: **قبل از هر بازسازی، export/بکاپ دیتابیس + بکاپ کلید الزامی است.**
