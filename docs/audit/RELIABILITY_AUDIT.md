# RELIABILITY_AUDIT — ممیزی قابلیت اطمینان تحویل

**پرسش اصلی:** آیا سیستم پس از ری‌استارت کامل، قطع شبکه، FloodWait و خطای دائمی
به‌صورت ایمن بازیابی می‌شود و آیا پیام تکراری/گم‌شده تولید می‌کند؟

---

## ۱. ضد تکرار (Duplicate delivery)

| لایه | mécanisme | شاهد |
|---|---|---|
| ورودی | یکتایی `(source_id, source_message_id)` | `uq_message_source_external` |
| صف | `enqueue` idempotent: یک job فعال per message | `queue_manager.py` |
| تحویل | یکتایی `(job_id, destination_id, operation_type)` | `uq_delivery` |
| نتیجهٔ نامشخص | `unknown_result` بدون گذار خروجی | `delivery_manager.ALLOWED_TRANSITIONS` |
| Adapter timeout/exception | طبقهٔ `ambiguous` → هرگز retry خودکار | `error_policy.py` |
| هم‌زمانی | claim اتمیک `UPDATE ... RETURNING` | `CLAIM_SQL` |
| زمان‌بند | یک delivery در هر تیک (سریال) | `scheduler.run_tick` |

**ارزیابی:** محافظت چندلایه و درست طراحی شده است. تنها سناریوی باقی‌ماندهٔ تکرار:
اپراتور به‌صورت دستی یک `unknown_result` را requeue کند در حالی که پیام واقعاً
ارسال شده بود — این تصمیم انسانی است و کد آن را خودکار نمی‌کند.

## ۲. پیام گم‌شده (Missing messages)

| سناریو | رفتار | ارزیابی |
|---|---|---|
| قطع شبکه هنگام ارسال | `NETWORK_ERROR` → pending → retry | درست |
| قطع تونل | `TUNNEL_DOWN` → release claim، بدون مصرف attempt | درست |
| توقف سراسری/VPN | release claim با backoff ۵ ثانیه | درست |
| سقوط فرایند در حال ارسال | `publishing` → `unknown_result` (بازبینی دستی) | **ایمن ولی ممکن است گم شود** تا مدیر تصمیم بگیرد |
| حذف پیام منبع | `FORWARD_SOURCE_DELETED` → failed، بدون retry | درست |
| job منقضی | پیش‌فرض TTL نداریم؛ صریحاً قابل تنظیم | درست (عمدی) |
| شکاف جمع‌آوری | `source_gaps` + `open_gaps/resolve_gap` | درست |

**نتیجه:** «گم شدن خاموش» وجود ندارد؛ اما «گم شدن نیازمند تصمیم انسانی» در
سناریوی crash mid-send طبیعی است. UI «نتایج نامشخص» برای همین ساخته شده است.

## ۳. FloodWait و نرخ

| مورد | پیاده‌سازی |
|---|---|
| تشخیص | آداپتور `retry_after` برمی‌گرداند؛ `FLOOD_WAIT` |
| توقف حساب | `queue.pause_account(destination_id, retry_after)` |
| penalty پایدار | `RateLimiter._penalty_seconds` در `settings` |
| بازگشت تدریجی | ۵ موفقیت → نصف penalty؛ زیر base → صفر |
| سقف | `HARD_MAX_PER_MINUTE=20`، حداقل فاصله ۳ثانیه |
| ری‌استارت | `last_sent_at` از DB، پس burst ندارد |

## ۴. خطاهای موقت/دائمی/مبهم

- طبقه‌بندی متمرکز در `error_policy.py` (جدول کامل در `CURRENT_ARCHITECTURE.md`).
- retry فقط برای `temporary` و تا `max_attempts=5` با `not_before`.
- پس از ۵ شکست: حساب مالک مقصد برای `failure_pause_seconds` (پیش‌فرض ۳۶۰۰) مکث
  می‌کند و delivery `failed` می‌شود.
- خطاهای دائمی هرگز retry نمی‌شوند (جلوگیری از حلقهٔ بی‌پایان روی توکن/گروه خراب).
- خطاهای مبهم `unknown_result` می‌شوند و در صف بازبینی می‌مانند.

## ۵. بازیابی پس از ری‌استارت

| جزء | وضعیت پس از ری‌استارت | شاهد |
|---|---|---|
| صف | job/delivery در DB می‌مانند | `queue_manager` |
| claimهای نیمه‌کاره | `StateManager.recover()` → `unknown_result` | `state_manager.py` |
| pacing | از `settings` بازیابی می‌شود | `rate_limiter.py` |
| offset ربات | در `settings`/`telegram_updates` | `SubBotService._stored_offset` |
| زیرربات‌ها | `start_enabled` در supervisor | `app.py::_sub_bot_supervisor` |
| محدودیت‌ها | `reap_stale_claims` در حلقهٔ نگهداری | `app.py` ~۳۰۹۵ |
| بکاپ | `maybe_auto_backup` در شروع | `app.run_forever` |

**ارزیابی:** بازیابی «ایمن» است (بدون ارسال دوباره). هزینهٔ آن این است که در crash
mid-send ممکن است یک پیام به بازبینی انسانی برود. برای یک سیستم انتشار، این
معاملهٔ درست است.

## ۶. ترتیب پیام و آلبوم

- ارسال کاملاً سریال است (`run_tick` یکی‌یکی)؛ ترتیب در سطح job با
  `ORDER BY priority DESC, created_at ASC, id ASC` حفظ می‌شود.
- آلبوم: گروه‌بندی بر `media_group_id` با debounce پیش‌فرض ۲ ثانیه
  (`source_collector.py`)؛ فوروارد آلبوم با `raw_json.ids` و `forwardMessage`
  انجام می‌شود.
- **ریسک:** اگر یک قسمت آلبوم دیر برسد (بیش از debounce)، می‌تواند پست جدا شود.
  مقدار ۲ ثانیه برای شبکهٔ کند می‌تواند کم باشد؛ قابل تنظیم است.

## ۷. قطع شبکه و تونل

- `require_proxy`/`require_vpn_isolation` باعث می‌شود در نبود تونل **هیچ** اتصال
  مستقیمی زده نشود (fail-closed).
- `wire_ready()` آداپتور، تحویل را pending نگه می‌دارد و attempt مصرف نمی‌شود.
- قطع VPN → `kill_switch` فعال → release claim با ۵ ثانیه backoff.
- `network/power.py` از sleep سیستم جلوگیری می‌کند تا حلقه‌ها زنده بمانند.

## ۸. ریسک‌های باقی‌مانده

| # | ریسک | اثر | شدت |
|---|---|---|---|
| R-1 | crash mid-send → `unknown_result` (نیازمند بازبینی دستی) | تأخیر/گم شدن تا تصمیم مدیر | متوسط |
| R-2 | SQLite با چند فرایند؛ قفل نوشتن | کندی موقت، timeout نگه‌داری | متوسط |
| R-3 | همهٔ چیز روی یک PC است؛ خاموشی = توقف کامل | بدون ۲۴/۷ واقعی تا استقرار ابر (K-001) | **بالا** |
| R-4 | رسیدن دیرهنگام قسمت آلبوم | پست جدا | کم |
| R-5 | `max_attempts=5` بدون هشدار به مشتری | مشتری متوجه شکست نمی‌شود مگر در پنل | کم |
| R-6 | مهاجرت روی DB زنده بدون dry-run خودکار | ریسک در به‌روزرسانی نسخه | متوسط |
| R-7 | تست‌ها همه mock هستند؛ هیچ canary واقعی دوره‌ای نیست | خطای واقعی تلگرام دیر کشف می‌شود | متوسط |

## ۹. جمع‌بندی

قابلیت اطمینان **طراحی‌شده و چندلایه** است: بدون retry کور، بدون ارسال دوبارهٔ
مبهم، با claim اتمیک و pacing پایدار. ضعف اصلی، **تک‌ماشینی بودن** و **نبود
پایش واقعی تلگرام** است، نه منطق صف.
