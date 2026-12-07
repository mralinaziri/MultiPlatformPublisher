# TELEGRAM_ADAPTER_ARCHITECTURE — معماری آداپتور تلگرام

**اصل:** Bot API و Telethon دو ابزار با قابلیت‌های متفاوت‌اند. هر عملیات باید
صریح بگوید کدام را لازم دارد؛ جایگزینی کور یکی با دیگری ممنوع است.

---

## ۱. ماتریس قابلیت (مرجع)

| عملیات | Bot API | Telethon (اکانت شخصی) | الزام |
|---|---|---|---|
| ارسال متن/عکس/فایل به گروهی که ربات ادمین است | ✅ | ✅ | Bot API |
| فوروارد اصل (`forwardMessage`) | ✅ | ✅ | Bot API + دسترسی خواندن منبع |
| خواندن `channel_post` کانالی که ربات ادمین است | ✅ webhook/poll | ✅ | Bot API |
| خواندن کانال خصوصی بدون ربات | ❌ | ✅ | Telethon |
| عضویت در گروه/کانال (join) | ❌ | ✅ | Telethon |
| افزودن ربات به گروه | ❌ | ✅ | Telethon + ادمین بودن کاربر |
| ارسال به گروهی که ربات را حذف کرده | ❌ | ✅ | Telethon |
| `getChatMember` برای بررسی عضویت | ✅ (برای خود ربات) | ✅ | Bot API |
| ارسال استوری | ❌ (Bot API پشتیبانی نمی‌کند) | ⚠️ محدود | تصمیم محصول |
| دانلود فایل تا ۲۰MB | ✅ `getFile` | ✅ بی‌سقف عملی | Bot API |
| آلبوم (media group) | ✅ با `media[]` | ✅ | Bot API |
| واکنش/ویرایش پیام پس از ارسال | ❌ (خارج از دامنه) | ✅ | فاز بعد |

> **نتیجهٔ طراحی:** Telethon فقط در Worker اجرا می‌شود، نه در Cloud. هر Job که
> `capability=telethon` می‌خواهد، فقط به Worker دارای Session داده می‌شود.

## ۲. مصرف آپدیت (تک‌مصرف‌کننده)

| حالت | مصرف‌کننده | تنظیم |
|---|---|---|
| ابری (پیش‌فرض هدف) | Worker webhook | `setWebhook` با `secret_token` |
| محلی/آفلاین‌گرید | poller روی PC | `deleteWebhook` قبل از شروع |
| تست | Mock | بدون شبکه |

**قاعدهٔ ADR-104:** هر توکن در هر لحظه **یک** مصرف‌کننده دارد. اگر PC روشن است و
می‌خواهید polling محلی، ابتدا webhook حذف می‌شود؛ اگر PC خاموش است، webhook ابری
تنها مصرف‌کننده است. حالت «هر دو» ممنوع.

## ۳. امنیت webhook

- `setWebhook` با `secret_token` تصادفی ۳۲+ کاراکتری برای هر ربات.
- Worker هدر `X-Telegram-Bot-Api-Secret-Token` را با مقدار ذخیره‌شده مقایسه
  می‌کند (زمان‌ثابت)؛ نبود/ناهمخوانی → ۴۰۱ بدون پردازش.
- مسیر شامل `botKey` غیرقابل‌حدس است، اما **امنیت اصلی از secret است، نه مسیر**.
- پاسخ < ۱ ثانیه؛ کار سنگین هرگز در webhook اجرا نمی‌شود.

## ۴. dedupe و ترتیب

| لایه | مکانیزم |
|---|---|
| update تکراری | `update_id` یکتا در D1 (`telegram_updates`) |
| پیام تکراری | `(source_id, source_message_id)` یکتا |
| Job تکراری | `idem_key = sha256(bot, chat, message, kind)` |
| آلبوم | `media_group_id` + debounce ۲ ثانیه در Worker دریافت‌کننده |
| ترتیب ارسال | سریال در Worker؛ اولویت `priority`, `created_at`, `id` |

## ۵. نرخ و FloodWait

- سقف سراسری: ۵ ارسال/دقیقه (قابل تنظیم تا ۲۰)؛ حداقل فاصله ۳ ثانیه.
- FloodWait → `pause_account(destination_id, retry_after)` و کاهش تدریجی بعد از
  ۵ موفقیت (همان `RateLimiter` فعلی؛ حفظ می‌شود).
- محدودیت chat: پیام‌های پشت‌سرهم به یک گروه با فاصلهٔ حداقلی؛ ارسال موازی به
  چند گروه از یک حساب ممنوع.
- Worker چندگانه: `account_leases` در D1 تضمین می‌کند یک حساب هم‌زمان فقط در یک
  Worker ارسال کند.

## ۶. رسانه

| مورد | قاعده |
|---|---|
| دانلود | Bot API تا ۲۰MB؛ بیشتر → Telethon یا خطای صریح `FILE_TOO_LARGE` |
| ذخیره | `data/media` روی Worker؛ در ابر فقط شناسه/متادیتا |
| رفع محدودیت کپشن | فرمت‌کنندهٔ فعلی + شکستن به پیام دوم |
| استوری | Pillow/ffmpeg؛ نبود ابزار = `STORY_NOT_SUPPORTED` |
| آلبوم | حفظ ترتیب با `position` و فوروارد گروهی |

## ۷. مجوز و انزوا

- هر Job `tenant_id` دارد و Worker قبل از هر تماس، مالکیت
  `destination → customer → bot` را بازبینی می‌کند (نه فقط اعتماد به payload).
- Worker هرگز از توکن یک مشتری برای ارسال به گروه مشتری دیگر استفاده نمی‌کند؛
  در D1 رابطهٔ `bot ↔ tenant` منبع این بررسی است.
- Session اکانت شخصی فقط برای **مالک** است؛ اگر آیندهٔ چندمشتری شد، یک Session
  جداگانه و یک Worker جداگانه لازم است (تصمیم باز — `OPEN-3`).

## ۸. خطا و ترجمه

- آداپتور خروجی استاندارد `PublishResult{status, error_code, retry_after, remote_id}`
  می‌دهد؛ هیچ متن فارسی/خام تلگرام به لایهٔ بالاتر نمی‌رود.
- `error_policy.telegram_error` مرجع ترجمه است (حفظ می‌شود).
- خطاهای ناشناخته هرگز retry کور نمی‌شوند (ambiguous).

## ۹. قرارداد کد آداپتور

```python
class TelegramAdapter(Protocol):
    capabilities: set[str]  # {"bot_api","forward","media","stories"}
    async def preflight(dest: str, op: str, has_caption: bool) -> Preflight
    async def send(req: SendRequest) -> PublishResult
    async def forward(req: SendRequest) -> PublishResult
    async def check_permission(dest: str) -> str  # permitted|denied|unknown
    async def check_source_access(source: str) -> str
    async def get_member(chat: str, user_id: str) -> str | None
    def wire_ready() -> bool
```

هر آداپتور باید `capabilities` را صادقانه اعلام کند؛ Worker بر اساس آن Job می‌گیرد.

## ۱۰. ADRهای مرتبط

ADR-104 (تک‌مصرف‌کننده)، ADR-105 (ماتریس قابلیت)، ADR-110 (webhook secret)،
ADR-111 (نتیجهٔ نامشخص).
