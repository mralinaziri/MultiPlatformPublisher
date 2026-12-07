# CURRENT_ARCHITECTURE — معماری فعلی (آنچه واقعاً هست)

**دامنه:** توصیف کد موجود، نه معماری مطلوب. پیشنهادها در
`REBUILD_RECOMMENDATIONS.md` آمده‌اند.

---

## ۱. نمای لایه‌ها

| لایه | ماژول | مسئولیت | ورودی/خروجی |
|---|---|---|---|
| دریافت | `mpp/collectors/telegram_updates.py` → `mpp/platforms/telegram_bot.py::BotUpdatePoller` | long-poll `getUpdates`، مسیردهی آپدیت (channel_post / callback / پیام خصوصی) | Telegram → `telegram_updates` |
| جمع‌آوری | `mpp/collectors/source_collector.py` | ساخت `Message` + `MediaAsset`، گروه‌بندی آلبوم، ذخیرهٔ خام | DB |
| مسیر | `mpp/routes/service.py` + `mpp/core/routing_engine.py` | `PublishRoute` → مقصدهای فعال، health | DB |
| صف | `mpp/core/queue_manager.py` | enqueue idempotent، claim اتمیک SQL، lease، TTL، finalize | DB |
| تحویل | `mpp/core/delivery_manager.py` | دروازهٔ مشتری، moderation، فرمت، مجوز، forward/copy، طبقه‌بندی خطا، retry | Adapter |
| آهنگ | `mpp/core/scheduler.py` + `rate_limiter.py` | پنجرهٔ فعالیت، سریال بودن، batch gap، drain | queue |
| آداپتور | `mpp/platforms/` | Bot API، MTProto، Bale، Rubika، Instagram، Mock | شبکه |
| مشتری | `mpp/customers/` | حساب، پلن، اعتبار، سهمیه، دروازه، آنبوردینگ، پرداخت دستی | DB |
| همکاری | `mpp/cooperation/` | گروه‌های کمکی، ربات‌های عضو، وظیفه، تأیید عضویت | DB + Bot API |
| رابط‌ها | `admin/bot.py`, `sub_bots.py`, `admin/desktop.py`, `dashboard.py`, `dashboard_ui.py`, `studio/`, `cli.py` | کنترل و پایش | App |
| ابر | `cloud/src/*.js` + `mpp/hybrid/` | وب‌هوک، آینهٔ D1، صف job، presence | Cloudflare |

## ۲. جریان یک پست (مسیر موفق)

1. ربات مدیر (یا زیرربات) یک `channel_post` می‌گیرد؛ poller آپدیت را در
   `telegram_updates` ثبت می‌کند (offset پایدار: `SubBotService._stored_offset`).
2. `SourceCollector` پیام را با کلید یکتای `(source_id, source_message_id)` ذخیره
   می‌کند (`uq_message_source_external`)، رسانه‌ها را در `media_assets` نگه می‌دارد.
   آلبوم‌ها بر اساس `media_group_id` و `album_debounce_seconds` (پیش‌فرض ۲ ثانیه،
   `mpp/config.py::TelegramConfig`) یک‌جا می‌شوند.
3. `PublishRouteService.destinations_for_source` مقصدهای واجد شرط را برمی‌گرداند.
4. `QueueManager.enqueue` برای هر `(destination_id, operation_type)` یک `Delivery`
   می‌سازد؛ برای پیام تکراری همان job فعال را برمی‌گرداند (بدون ارسال دوباره).
5. `Scheduler.run_tick` فقط **یک** delivery را در هر تیک claim و پردازش می‌کند؛
   `CLAIM_SQL` اتمیک است و همهٔ دروازه‌ها (account enabled، flood، مشتری) در همان
   `UPDATE ... WHERE id = (SELECT ...)` اعمال می‌شوند.
6. `DeliveryManager.process` به‌ترتیب: برندینگ/متن → دروازهٔ مشتری (بلوکه = صفر
   تماس شبکه) → moderation → انتخاب آداپتور → بررسی تونل → preflight →
   `getChatMember` کش‌شده → forward اصل یا copy + فرمت → ثبت `DeliveryAttempt`.
7. نتیجه در `deliveries` و `delivery_attempts` ثبت و job نهایی می‌شود.

## ۳. ماشین حالت تحویل

`ALLOWED_TRANSITIONS` در `mpp/core/delivery_manager.py`:

```
pending → publishing | stopped
publishing → published | failed | needs_manager_review | stopped | unknown_result | pending
failed → pending            (requeue دستی)
needs_manager_review → pending | stopped | published | expired_in_review
stopped → pending
published / unknown_result / expired_in_review → (پایان)
```

`unknown_result` عمداً **بدون** گذار خروجی است: نتیجهٔ نامشخص هرگز خودکار دوباره
ارسال نمی‌شود (ضد ارسال تکراری).

## ۴. طبقه‌بندی خطا

`mpp/core/error_policy.py` سه کلاس دارد:

| کلاس | نمونه کدها | رفتار |
|---|---|---|
| `temporary` | `FLOOD_WAIT`, `TELEGRAM_5xx`, `NETWORK_ERROR`, `TUNNEL_DOWN`, `PROXY_UNAVAILABLE` | retry با backoff تا `max_attempts=5` |
| `permanent` | `BOT_REMOVED`, `PERMISSION_DENIED`, `DESTINATION_INVALID`, `CAPTION_TOO_LONG`, `CUSTOMER_NO_BALANCE` … | بدون retry؛ `failed` یا `needs_manager_review` |
| `ambiguous` | `ADAPTER_EXCEPTION`, `STALE_CLAIM`, `TIMEOUT`, `INTERRUPTED_BY_RESTART` | `unknown_result`؛ فقط بازبینی انسانی |

ترجمهٔ متن خطای تلگرام به کد موتور در `telegram_error()` همان فایل است
(مثلاً «bot was kicked» → `BOT_REMOVED`).

## ۵. بازیابی پس از ری‌استارت

- `StateManager.recover()` (`mpp/core/state_manager.py`) تمام `deliveries.publishing`
  را به `unknown_result` با کد `INTERRUPTED_BY_RESTART` می‌برد.
- پیش از آن نیز `Scheduler` در حلقهٔ نگهداری `queue.reap_stale_claims` را صدا می‌زند
  (`mpp/app.py` ~خط ۳۰۹۵) تا claimهای کهنهٔ بدون process زنده بسته شوند.
- jobهای pending در DB می‌مانند؛ TTL پیش‌فرض **هیچ** است
  (`QueueManager.__init__`: «jobs NEVER expire» مگر صریحاً تنظیم شود).
- `RateLimiter` آخرین زمان ارسال و penalty را در `settings` ذخیره می‌کند، پس
  ری‌استارت باعث burst نمی‌شود.

## ۶. اتصال‌ها در `App` (نقطهٔ تجمع)

`mpp/app.py::App.__init__` همهٔ سرویس‌ها را می‌سازد: `DatabaseManager`,
`CredentialStore`, `QueueManager`, `DeliveryManager`, `Scheduler`,
`CustomerService`, `PlansService`, `CooperationService`,
`BotMembershipVerifier`, `PublishRouteService`, `HybridService`, `AdminBot`,
`SubBotService`, `BotUpdatePoller`, `TunnelManager`, `BackupManager`.
این فایل ۳۳۴۱ خط است و به‌تنهایی گر‌هگاه (God object) سیستم محسوب می‌شود.

## ۷. رابط‌ها و مالکیت state

| رابط | فرایند | state | نکته |
|---|---|---|---|
| ربات مدیر | همان فرایند `mpp run` | DB + `settings` | تک poller برای هر توکن |
| زیرربات‌ها | thread به‌ازای هر اکانت (`SubBotService._loop`) | DB + offset در settings | منوی هر ربات در `sub_bot_configs.config_json` |
| دسکتاپ Tk | فرایند جدا (`mpp gui`) | همان DB (WAL) | snapshot loop + SQLite busy_timeout |
| داشبورد وب | فرایند جدا (`mpp dashboard`) | همان DB | فقط `127.0.0.1`، کوکی HttpOnly |
| Studio PySide6 | فرایند جدا | همان DB | پوشش صفحات کمتر از Tk |
| Worker ابری | Cloudflare | D1 + Queue | کد جدا؛ همگام با `HybridService` |

نتیجهٔ معماری: **یک SQLite مشترک با چند نویسندهٔ فرایندی**. WAL + `busy_timeout`
این را قابل‌تحمل می‌کند، ولی منبع اصلی پیچیدگی و ریسک قفل است.

## ۸. مرزهای ابر/محلی

- `HybridService` قلب، sync دوره‌ای (فاصله، توکن‌های رمزنگاری‌شده، digest مشتریان)
  و claim/result jobها را انجام می‌دهد (`mpp/hybrid/service.py`).
- Worker در نبود PC وب‌هوک را می‌گیرد، در D1 صف می‌کند و با `cron */5` نگهبانی می‌کند.
- وقتی PC روشن می‌شود، jobها claim و با همان موتور محلی اجرا می‌شوند
  (`mpp/hybrid/jobs.py`: `_bot_update`, `_channel_post`, `_admin_update`).
- **این مسیر در محیط واقعی استقرار/آزمایش نشده است** (K-001/K-050 در
  `docs/project-memory/KNOWN_ISSUES.md`).

## ۹. نقاط قوت معماری فعلی

1. **Fail-Closed واقعی**: `live_confirmed` + `arm` + kill switch + تونل اجباری؛
   هیچ مسیری برای دور زدن این گیت‌ها در رابط‌ها پیدا نشد.
2. **ضد تکرار در سه لایه**: یکتایی پیام منبع، `enqueue` idempotent، و
   `unknown_result` بدون retry خودکار.
3. **تاکسونومی خطا** متمرکز و تست‌شده؛ رفتار temporary/permanent/ambiguous یکسان
   در همهٔ آداپتورها.
4. **claim اتمیک SQL** به‌جای read-then-write؛ دروازهٔ مشتری یک‌بار در Python و
   یک‌بار در SQL از یک منبع (`gate.py`).
5. **پایداری pacing** در DB؛ ری‌استارت burst نمی‌سازد.

## ۱۰. نقاط ضعف ساختاری

1. `App` و `cli.py` و `desktop.py` سه فایل بسیار بزرگ با مسئولیت‌های مخلوط.
2. سه رابط گرافیکی موازی (Tk، Studio، دو داشبورد وب) با پوشش ناهمسان.
3. دو مرجع معماری موازی (`ARCHITECTURE.md` ریشه و `docs/ARCHITECTURE.md`) — K-032.
4. منطق کسب‌وکار در چند جا تکرار شده (مثلاً محاسبهٔ وضعیت گروه در viewmodel،
   desktop و bot).
5. لایهٔ ابری بدون CI/استقرار خودکار و بدون تست یکپارچه با Worker واقعی.
