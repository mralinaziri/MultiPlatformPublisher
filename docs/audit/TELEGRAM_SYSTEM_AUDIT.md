# TELEGRAM_SYSTEM_AUDIT — ممیزی سیستم تلگرام

**روش:** بازرسی کد + اجرای مجموعهٔ تست آفلاین (Bot API جعلی). هیچ تماس واقعی با
تلگرام انجام نشد (طبق محدودهٔ میسیون).

**قاعدهٔ وضعیت:**

- **Working** = کد کامل + تست خودکار مربوط سبز است.
- **Partially working** = کد هست اما پوشش/مسیر خاصی ناقص یا فقط در یک حالت تست شده.
- **Broken** = مسیر کد با شاهد مشخص شکست می‌خورد.
- **Missing** = وجود ندارد.
- **Unknown** = کد هست ولی هیچ شاهدی (تست واقعی/محیط) برای رفتار آن نداریم.

---

## ۱. پیاده‌سازی ربات‌ها

| مؤلفه | فایل | نقش | وضعیت |
|---|---|---|---|
| ربات مدیر (owner) | `mpp/admin/bot.py::AdminBot` | ۳۶+ فرمان مدیریتی، دکمه‌های inline، تأیید/رد، پنل | Working (تست‌شده آفلاین) |
| زیرربات‌ها (per-bot) | `mpp/sub_bots.py::SubBotService` | یک poller و منوی مستقل برای هر ربات ساختهٔ مالک | Working (تست‌شده آفلاین) |
| ربات همکاری | همان `SubBotService.cooperation_callback` + `mpp/cooperation/` | توزیع گروه، وظیفه، تأیید | Partially (تأیید واقعی نیازمند توکن هر ربات؛ K-051) |
| ربات هاب/برند | `mpp/hub/ui.py` + زیرربات | محتوا، نمونه‌کار، محصول | Working (تست‌شده) |
| دستیار AI در ربات | `mpp/ai/support.py`, `mpp/ai/assistant.py` | پاسخ OpenAI-compatible با سهمیه | Working اگر کلید تنظیم شود؛ وگرنه خاموش (fail-closed) |

## ۲. توکن‌ها و پیکربندی

- توکن ربات مدیر: `MPP_BOT_TOKEN` **یا** توکن ذخیره‌شده در `api_credentials`
  (رمزنگاری‌شده با AES-GCM، AAD مخصوص هر account) — `mpp/security/store.py`.
- توکن هر زیرربات: رکورد جدا در `api_credentials`؛ در `sub_bot_configs` فقط
  شناسه/یوزرنیم/منو ذخیره می‌شود، **هرگز توکن**.
- `TelegramConfig.bot_enabled` و `admin_ids` در `mpp/config.py`.
- هیچ توکنی در HTML/JSON/لاگ چاپ نمی‌شود؛ `mpp/logging_setup.py::RedactionFilter`
  الگوهای `[BOT_TOKEN]`، `[SESSION]`، `[PHONE]`، `[HEX]` را می‌پوشاند.

## ۳. دریافت پیام: Polling یا Webhook

| مسیر | مکانیزم | شاهد |
|---|---|---|
| محلی (PC) | **Long polling** `getUpdates` با timeout قابل تنظیم (`update_poll_timeout=25`) | `mpp/platforms/telegram_bot.py::get_updates` |
| چند ربات | یک poller به‌ازای هر توکن؛ توکن تکراری poller دوم نمی‌گیرد | `mpp/app.py` ~۳۷۶–۴۳۰ |
| زیرربات | thread مستقل + offset پایدار در `settings` | `SubBotService._loop/_save_offset` |
| ابری | **Webhook** در Worker | `cloud/src/index.js` (`WEBHOOK_PATH`) |

تلگرام اجازهٔ دو مصرف‌کنندهٔ `getUpdates` برای یک توکن نمی‌دهد؛ کد این را با
`deleteWebhook` هنگام شروع poll محلی مدیریت می‌کند
(`telegram_bot.py` ~خط ۲۱۳). **استفادهٔ هم‌زمان webhook ابری و polling محلی برای
یک توکن، ریسک واقعی است** و در استقرار کامل باید صریح تعیین شود (نگاه کنید به
`CLOUD_INFRASTRUCTURE_AUDIT.md`).

## ۴. اکانت شخصی و Session

| مورد | جزئیات | وضعیت |
|---|---|---|
| کتابخانه | Telethon (`mpp/platforms/telegram/user_adapter.py`, `telegram_session.py`) | Working (تست آفلاین) |
| مسیر session | `data/user.session` (config) — در `.gitignore` (`*.session`) | Working |
| ورود | `mpp auth login` (شماره/api_id/api_hash) | Implemented؛ اجرای واقعی تأییدنشده |
| پروکسی | SOCKS5/HTTP با `PySocks`؛ در کار جاری به `socks5h://` تغییر کرده | کار در جریان (uncommitted) |
| کاربرد | join لینک‌ها، افزودن ربات، ارسال با `kind=user` برای گروه‌های ضد ربات | Partially: منطق هست، تست واقعی نیست |

## ۵. مدیریت منابع (Sources)

| قابلیت | شاهد | وضعیت |
|---|---|---|
| افزودن/ویرایش/غیرفعال‌سازی | `App.create_source`, `Source` model | Working |
| تأیید مجوز منبع (`permitted/unknown`) | `App.approve_source` | Working |
| جمع‌آوری channel_post | `collectors/source_collector.py` | Working |
| checkpoint/شکاف | `source_checkpoints`, `source_gaps`, `App.open_gaps/resolve_gap` | Working |
| لینک‌های دعوت/invite | `collectors/links.py`, `Link`, `LinkMembership` | Working |
| join با governor | `collectors/join_governor.py` | Partially (نیازمند اکانت شخصی واقعی) |

## ۶. مدیریت مقصدها (Destinations)

| قابلیت | شاهد | وضعیت |
|---|---|---|
| افزودن گروه/کانال | `App.create_destination`, `import_destinations` | Working |
| تخصیص اکانت ارسال | `Destination.assigned_account_id` | Working |
| فعال/غیرفعال | `App.toggle_destination` | Working |
| بررسی عضویت | `getChatMember` با کش TTL (`permission_cache_seconds=3600`) | Working (mock) / Unknown (واقعی) |
| بررسی جواز ارسال | `adapter.preflight` + `MembershipGate` | Working |
| health/history | `Destination.health_status`, `App.group_history` | Working |

## ۷. دریافت و فوروارد پیام

| قابلیت | جزئیات | وضعیت |
|---|---|---|
| فوروارد اصل | `forwardMessage` با `source_ref` + `source_message_ids`؛ نیازمند دسترسی خواندن منبع | Working (mock) |
| fallback به copy | `telegram.forward_fallback` = `review` (پیش‌فرض) یا `copy` | Working |
| ارسال متن/عکس/ویدیو/فایل | `SendRequest` + آداپتور | Working |
| آلبوم | گروه‌بندی `media_group_id` + debounce ۲ثانیه + `raw_json.ids` | Working |
| استوری | `media/transformer.py` (Pillow/ffmpeg) و `STORY_NOT_SUPPORTED` | Partially (وابسته به ffmpeg؛ K-021) |
| حذف پیام مبدأ | `FORWARD_SOURCE_DELETED` → `failed` بدون retry | Working |
| ویرایش پیام | ویرایش محتوا پس از ارسال پشتیبانی نمی‌شود | Missing |
| حذف پیام از مقصد | فقط مدیر به‌صورت دستی در تلگرام | Missing |

## ۸. زمان‌بندی و تکرار

| قابلیت | شاهد | وضعیت |
|---|---|---|
| پنجرهٔ فعالیت ۱۰:۰۰–۲۲:۰۰ | `Scheduler.in_window` | Working |
| سریال بودن ارسال | `run_tick` یک delivery در هر تیک | Working |
| فاصلهٔ batch | `batch_gap_seconds` / `inter_batch_gap_seconds` | Working |
| pacing تطبیقی + FloodWait | `RateLimiter` (پایدار در DB) | Working |
| زنجیرهٔ تکرار | `mpp/repetition/manager.py` + `repetition_chains` | Working (تست آفلاین) |
| توقف/مکث | `set_global_stop`, `pause_forwarding`, kill switch | Working |

## ۹. مسیردهی مشتری و مجوزها

| قابلیت | شاهد | وضعیت |
|---|---|---|
| مسیر انتشار | `publish_routes`, `route_destinations`, `PublishRouteService` | Working |
| اتصال مقصد به مشتری | `CustomerDestination` (unique) + `Destination.customer_id` | Working |
| انزوای مشتری | دروازهٔ SQL + claim + محدودیت انتخاب گروه | Working |
| مجوز مدیر | `admin_ids` + `bot_admins` (جدول) + `AdminBot._allowed` | Working |
| محدودیت ادمین‌های اضافه | `uq_bot_admin (account_id, telegram_user_id)` | Working |

## ۱۰. تأیید عضویت

| مسیر | مکانیزم | وضعیت |
|---|---|---|
| اپراتور/کانال | `mpp/membership.py::is_member` → `getChatMember` + `MembershipGate` TTL | Working (mock) |
| همکاری | `mpp/cooperation/verifier.py::BotMembershipVerifier` برای هر ربات | Partially — نیازمند توکن همان ربات و حضورش در گروه (K-051) |
| مقصد | verdict `permitted/denied/unknown`؛ فقط `permitted` مجاز است | Working |
| منبع | `check_source_access` + کش | Working |

## ۱۱. ناسازگاری‌های شناسایی‌شده در این حوزه

1. **پوشش واقعی صفر**: هیچ تستی با تلگرام واقعی وجود ندارد (K-020). همهٔ
   «Working»ها یعنی «در شبیه‌ساز Bot API سبز»، نه «در تلگرام دیده‌شده».
2. **دو مصرف‌کنندهٔ آپدیت** (webhook ابری + polling محلی) در حالت اجرای هم‌زمان
   می‌توانند رقیب شوند؛ کد محلی `deleteWebhook` می‌زند ولی Worker مستقلاً webhook
   ثبت می‌کند (`HybridService`). این تعارض در استقرار واقعی حل نشده است.
3. **همکاری** نمی‌تواند ربات را به گروه اضافه کند (محدودیت ذاتی تلگرام)؛ ماژول
   درست این را می‌پذیرد اما UI ممکن است انتظار خودکارسازی ایجاد کند.
4. **ویرایش/حذف پس از ارسال** وجود ندارد؛ برای محصول انتشار محتوایی، این یک
   شکاف محصولی است، نه باگ.

## ۱۲. جمع‌بندی وضعیت قابلیت‌ها

- Working (تست آفلاین سبز): دریافت، جمع‌آوری، صف، تحویل، فوروارد، آلبوم،
  زمان‌بندی، pacing، مجوز/عضویت (mock)، مسیرها، زنجیرهٔ تکرار، پنل‌های ربات.
- Partially: اکانت شخصی واقعی، استوری، همکاری، ابر/هیبرید، Hub.
- Broken: مورد مشخصی که در بازرسی کد با شاهد قطعی شکست بخورد یافت نشد.
- Missing: ویرایش/حذف پس از ارسال، جست‌وجوی پیام، پشتیبانی رسانهٔ Bale/Rubika.
- Unknown: هر رفتار وابسته به شبکهٔ واقعی تلگرام و استقرار ابری.
