# BUSINESS_LOGIC_AUDIT — ممیزی منطق کسب‌وکار

**مرجع کد:** `mpp/customers/`, `mpp/cooperation/`, `mpp/routes/`, `mpp/core/gate`.

---

## ۱. چرخهٔ عمر مشتری

| گام | پیاده‌سازی | شاهد | وضعیت |
|---|---|---|---|
| ثبت‌نام | `CustomerService.create_customer` (کد یکتا `uq_customer_code`) | `mpp/customers/service.py` | Working |
| شناسایی | `telegram_user_id` / `telegram_username` / کد مشتری | همان + `SubscriberOnboarding` | Working |
| انتخاب پلن | `PlansService.save` + `set_plan` (snapshot `group_limit` روی رکورد مشتری) | `customers/plans.py` | Working |
| انقضا | `days_left`, `run_period_maintenance`, `ensure_period` | `gate.py`, `service.py` | Working |
| تمدید/تغییر پلن | `extend_subscription`, `change_subscription_plan`, `set_expiration_date` | `service.py` | Working |
| تعلیق/فعال‌سازی | `suspend`, `activate`, `set_customer_status` | `service.py` | Working |
| کیف پول | `add_credits`, `charge_delivery`, `CreditTransaction` | `service.py` | Working |
| پرداخت دستی | `PaymentReceipt` + تأیید مالک | `customers/payments.py` | Working |
| خرید درون‌ربات | `plans_view` / `handle_receipt_photo` در `sub_bots.py` | تست `test_subbot_purchase` | Working (تست آفلاین) |
| آنبوردینگ اجباری | `OnboardingService` (۲ ربات + کانال + رضایت) و دروازهٔ `onboarding` | `customers/onboarding.py`, `gate.py` | Working |

## ۲. دروازهٔ ارسال (قلب منطق تجاری)

`mpp/customers/gate.py` تنها منبع حقیقت است و همان قاعده را در دو شکل می‌دهد:

| قاعده | SQL | Python |
|---|---|---|
| مشتری فعال | `status='active'` | `status == "active"` |
| آنبوردینگ تأییدشده | `onboarding_required=0 OR state='verified'` | همان |
| اعتبار مثبت | `balance > 0` | `balance > 0` |
| سهمیهٔ دوره | `quota_limit=0 OR quota_used < quota_limit` | همان |
| سهمیهٔ روزانه | `daily_limit=0 OR ... OR daily_used < daily_limit` | همان |

این predicate در `QueueManager.CLAIM_SQL`، `account_ids_with_work` و UI استفاده
می‌شود؛ بنابراین «UI می‌گوید مجاز» و «موتور claim می‌کند» نمی‌توانند واگرا شوند.

**نکتهٔ مهم:** `balance <= 0` ارسال را متوقف می‌کند اما تحویل‌ها را **pending**
نگه می‌دارد (نه failed)؛ شارژ دوباره آن‌ها را ادامه می‌دهد. این تصمیم در کد مستند
شده است (`queue_manager.py` کامنت `Product gate`).

## ۳. سهمیه و محدودیت‌ها

| محدودیت | محل | مقدار پیش‌فرض |
|---|---|---|
| ارسال در دقیقه | `SendPolicy.max_per_minute` | ۵ (سخت‌گیرانه تا ۲۰) |
| حداقل فاصلهٔ ارسال | `MIN_SEND_INTERVAL_SECONDS` | ۳ ثانیه |
| سهمیهٔ دوره | `Customer.quota_limit` | per-customer |
| سهمیهٔ روزانه | `Customer.daily_limit` + `MPP_DAILY_RESET_HOUR` | خاموش/۰ |
| تعداد گروه | `SubscriptionPlan.group_limit` (0=بی‌نهایت) | ۳۰/۴۰/۵۰ |
| ظرفیت مقصد در job | `max_destinations_per_job` | ۰ (بی‌نهایت) |
| تعداد تلاش | `DeliveryManager.max_attempts` | ۵ |

## ۴. پرداخت و اعتبار

- کیف پول از `credit_transactions` (ledger) تغذیه می‌شود؛ کسر پس از انتشار موفق با
  `on_published` (`delivery_manager.py` → `CustomerService.charge_delivery`).
- پرداخت دستی: رسید → `PaymentReceipt` → تأیید مالک → شارژ/تمدید.
- **پرداخت آنلاین پیاده‌سازی نشده است.** هیچ درگاه بانکی/درگاه پرداخت در کد نیست؛
  بخش‌های `wallet`/`plans` فقط «انتخاب پلن + ارسال رسید» دارند.

## ۵. انزوای مشتری

| مسیر | شاهد | ارزیابی |
|---|---|---|
| مقصد → مشتری | `Destination.customer_id` | درست |
| انتخاب گروه | `CustomerDestination` unique + `select_destinations` | درست |
| claim ارسال | `gate_sql(de.customer_id)` در `CLAIM_SQL` | درست |
| گزارش‌ها | `CustomerService.usage` بر اساس `customer_id` | درست |
| همکاری | جدول‌های `coop_*` مستقل از مشتریان | درست (عمدی) |
| مسیرها | `PublishRoute.customer_id` | درست |

نتیجه: مرز مشتری در سطح **داده** محکم است؛ هیچ API عمومی/HTTP بدون احراز هویت
وجود ندارد که با `customer_id` قابل دستکاری باشد.

## ۶. تخصیص ربات و گروه

| قابلیت | شاهد | وضعیت |
|---|---|---|
| تخصیص توکن به اکانت | `CredentialStore.set_bot_token/get_bot_token` | Working |
| افزودن ربات به گروه‌ها | `App.add-bot-to-groups` (نیازمند اکانت شخصی) | Implemented؛ واقعی تأییدنشده |
| تخصیص گروه به ربات | `Destination.assigned_account_id` | Working |
| پویا شدن زیرربات‌ها | `_sub_bot_supervisor`, `SubBotService.start_enabled` | Working |
| گروه پایه/رایگان | `helper_pool` (Destination) و `coop_groups` | Working |

## ۷. ماژول همکاری (Cooperation)

| قاعده | پیاده‌سازی | ارزیابی |
|---|---|---|
| توزیع تک‌لینک گروه | `batch_size=1` پیش‌فرض | درست |
| ربات‌های غایب اجباری | `bots_per_task=2` | درست |
| تأیید واقعی عضویت | `BotMembershipVerifier` با `getChatMember` | درست (وابسته به توکن؛ K-051) |
| تخصیص اتمیک | ایندکس یکتای جزئی `uq_coop_open_task_group` | درست |
| مهلت/آزادسازی | `release_expired`, `task_timeout_minutes=60` | درست |
| «وظیفهٔ بعدی» | `request_task(exclude_group_id=...)` | درست |
| عدم تکرار فوری | گروه اخیر به همان همکار داده نمی‌شود | درست |
| همگامی با pool | `cooperation_seed_from_pool` (فقط خواندن `helper_pool`) | درست |

## ۸. ناسازگاری‌ها و ریسک‌های منطقی

1. **مرجع مرده در مستند کد**: docstring `mpp/customers/plans.py` به
   `wallet.PLAN_PRICES_TOMAN` ارجاع می‌دهد، ولی چنین ماژول/ثابتی در `mpp/` وجود
   ندارد (grep هیچ نتیجه‌ای نداد). قیمت واقعی فقط `SubscriptionPlan.price_toman`
   است. یعنی **یک منبع قیمت** داریم، اما کامنت، خواننده را گمراه می‌کند.
2. **تغییر پلن و snapshot**: سقف گروه در رکورد مشتری snapshot می‌شود؛ تغییر بعدی
   پلن، تاریخ را بازنویسی نمی‌کند (عمدی) اما کاربر ممکن است انتظار «اثر فوری»
   داشته باشد — باید در UI صریح شود.
3. **سهمیهٔ روزانه** به‌طور پیش‌فرض خاموش است؛ فروش پلن‌هایی که «سهمیهٔ روزانه» را
   تبلیغ می‌کنند بدون فعال‌کردن `daily_quota_enabled` بی‌اثر است.
4. **کسر اعتبار پس از ارسال**: اگر hook خطا بدهد، ارسال انجام شده ولی اعتبار کم
   نشده است (خطا log می‌شود، تراکنش برنمی‌گردد). ریسک درآمدی، نه خرابی سرویس.
5. **چند تعریف از «مشتری فعال»**: `status == 'active'` در دروازه، اما بعضی نمایش‌ها
   از `suspended`/`expired` هم استفاده می‌کنند؛ منبع واحد `gate.py` است ولی UIها
   مستقل محاسبه می‌کنند (ریسک واگرایی نمایش).
6. **همکاری و مقصد مشترک**: گروه‌های همکاری از `destinations` کپی می‌شوند و بعد
   مستقل‌اند؛ حذف از یک طرف، طرف دیگر را تغییر نمی‌دهد (عمدی، اما نیازمند مستندسازی
   برای مالک).

## ۹. جمع‌بندی

منطق تجاری **کامل‌تر از حد انتظار** است: پلن، اعتبار، سهمیه، آنبوردینگ، تعلیق،
ledger و دروازهٔ یکپارچه. شکاف اصلی، **نبود پرداخت آنلاین** و **دوگانگی قیمت/پلن**
و **وابستگی UIها به محاسبهٔ مستقل** است.
