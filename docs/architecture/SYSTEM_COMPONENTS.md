# SYSTEM_COMPONENTS — فهرست اجزا و قراردادها

هر جزء: مسئولیت · وابستگی · ورودی/خروجی · وضعیت فعلی (Preserve/Refactor/Rebuild) · ADR.

---

## ۱. Cloud Control Plane (Cloudflare)

| جزء | مسئولیت | ورودی | خروجی | وضعیت | ADR |
|---|---|---|---|---|---|
| `edge/router` | مسیردهی درخواست‌ها، CORS، 404 | HTTPS | Response | Refactor (از `cloud/src/index.js`) | 101,102 |
| `edge/webhook` | تأیید `X-Telegram-Bot-Api-Secret-Token`، dedupe update | Telegram POST | update row | Rebuild (تأیید secret ندارد) | 110 |
| `edge/light` | منو، پلن، خرید، رسید، وضعیت | update | پاسخ تلگرام | Preserve (پس از تست) | 105 |
| `edge/identity` | مشتری/ربات/همکار، نقش | update/claim | tenant context | Refactor | 108 |
| `edge/subscription` | اعتبار، پلن، سهمیه، انقضا | job/request | allow/deny + دلیل | Refactor (از `gate.py`) | 108 |
| `edge/jobs` | ساخت/lease/result، idempotency | engine API | job rows | Refactor (D1) | 102,103 |
| `edge/schedule` | Cron: lease منقضی، موتور آفلاین، یادآوری | Cron | events | Preserve | 103 |
| `edge/presence` | DO: heartbeat، online/offline | engine API | وضعیت | Preserve | 103 |
| `edge/admin` | `/api/infra`, `/api/webhooks` (فقط مالک) | Bearer | JSON | Preserve | 110 |
| `edge/events` | رخداد قابل‌مشاهده (خطا/صف/موتور) | internal | D1 events | Preserve (`19f51ba`) | 111 |
| `edge/notify` | اعلان مالک/مشتری از سمت ابر | job result | Telegram send | Refactor | 111 |

## ۲. Execution Worker (Windows، بعداً هر میزبان)

| جزء | مسئولیت | وابستگی | وضعیت | ADR |
|---|---|---|---|---|
| `worker/runner` | چرخهٔ عمر، heartbeat، reconnect | cloud client | Refactor (از `HybridEngine`) | 103 |
| `worker/lease` | claim/ack/result، تلاش مجدد کنترل‌شده | D1 API | Refactor | 103 |
| `worker/handlers/*` | اجرای kindهای job | domain | Refactor (`hybrid/jobs.py`) | 103 |
| `worker/capabilities` | اعلام توانایی (bot_api، telethon، media) | config | **New** | 103 |
| `worker/local_db` | SQLite اجرا: پیام، رسانه، تلاش، صف محلی | connection | Preserve | 106 |
| `worker/recovery` | reap، unknown، restart | queue_manager | Preserve | 111 |
| `worker/poller` | دریافت آپدیت در حالت محلی | Bot API | Preserve | 104 |
| `worker/session` | Telethon lifecycle | session file | Preserve | 105 |

## ۳. Domain (مشترک بین Worker و Cloud با کد جدا)

| جزء | مسئولیت | وضعیت | ADR |
|---|---|---|---|
| `domain/delivery` | ماشین حالت، گیت، فرمت، forward/copy | Preserve (`delivery_manager`) | 111 |
| `domain/queue` | enqueue/claim/finalize | Preserve (`queue_manager`) | 111 |
| `domain/errors` | تاکسونومی و ترجمه | Preserve (`error_policy`) | 111 |
| `domain/pacing` | نرخ و FloodWait | Preserve (`rate_limiter`) | 111 |
| `domain/gate` | قاعدهٔ واحد مجازبودن | Preserve (`customers/gate.py`) | 108 |
| `domain/customers` | پروفایل، پلن، اعتبار، ledger | Refactor (`customers/service.py`) | 108 |
| `domain/cooperation` | گروه، همکار، وظیفه | Preserve (`cooperation/`) + افزودن batch=5 | 112? (ADR-115) |
| `domain/content` | انتخاب منبع، آلبوم، فیلتر | Preserve | 111 |
| `domain/routing` | route → destinations | Preserve | 111 |

## ۴. Adapters

| آداپتور | قابلیت | محدودیت واقعی |
|---|---|---|
| `telegram/bot_api` | send، forward، getChatMember، webhook، getFile | بدون MTProto، بدون join، سقف دانلود ۲۰MB در Bot API |
| `telegram/mtproto` | join، add-bot، خواندن کانال خصوصی، ارسال به گروه ضدربات | نیازمند Session، فقط روی Worker |
| `bale` | متن | بدون رسانه |
| `rubika` | متن | بدون رسانه |
| `instagram` | Graph API | مسدود عمدی (`BLOCKED_BY_STORAGE_POLICY`) |
| `mock` | تست | فقط CI |

## ۵. Interfaces

| رابط | مسئولیت | وضعیت | ADR |
|---|---|---|---|
| `ui/desktop` (Tk) | مدیریت کامل، پایش | Preserve کوتاه‌مدت | 109 |
| `ui/web` (جدید) | کنسول واحد آینده | New (فاز ۳) | 109 |
| `ui/cli` | اتوماسیون/عملیات | Refactor (تقسیم `cli.py`) | 109 |
| `ui/studio` | PySide6 | **Freeze** (توسعه متوقف) | 109 |
| `admin/bot` | ربات مدیر | Preserve | 105 |
| `sub_bots` | ربات‌های مشتری | Preserve + تفکیک سرویس | 105 |

## ۶. Infra

| جزء | مسئولیت | وضعیت |
|---|---|---|
| `infra/db` | اتصال، WAL، مهاجرت | Preserve |
| `infra/security` | AES-GCM، DPAPI، escrow، redaction | Preserve |
| `infra/logging` | ساختار، redaction، چرخش | Preserve |
| `infra/metrics` | نمونه‌گیری | Preserve |
| `infra/tunnel` | Xray/xhttp، probe | Preserve (K-052) |
| `infra/backup` | رمزنگاری‌شده، زمان‌بندی | Preserve + offsite (فاز ۵) |
| `infra/http` | کلاینت امضاشده ابر | Preserve (`hybrid/client.py`) |

## ۷. قراردادهای بین‌جزء (v1)

| قرارداد | شکل | قاعده |
|---|---|---|
| Engine API | `POST /engine/{heartbeat,sync,claim,result}` + HMAC | timestamp ±۵ دقیقه، body hash، `engine_id` |
| Job | `{job_id, kind, tenant, payload, idem_key, attempt, lease_until}` | payload حداکثر ۱۲۸KB (سقف پیام Queue) |
| Result | `{job_id, attempt_key, status, remote_id?, error_code?, detail?}` | `attempt_key` یکتا؛ تکرار نتیجه بی‌اثر |
| Light command | update → پاسخ ≤ ۱ invocation | بدون تماس سنگین |
| Admin API | Bearer `ADMIN_TOKEN` + origin allowlist | فقط مالک |

## ۸. اجزای حذف/ادغام‌شونده

| مورد | اقدام | دلیل |
|---|---|---|
| `admin/control_panel.py` | ادغام در `ui/desktop` یا حذف | پنل Tk دوم |
| `studio/` | Freeze سپس حذف | پوشش کم، هزینهٔ نگهداری |
| `platforms/base_adapter.py` / `contract.py` | یکی مرجع، بقیه حذف | قرارداد موازی |
| `dashboard_ui.py` | ادغام در `ui/web` | HTML غول |
| `telegram/telegram_user_adapter_alias.py` | حذف پس از تأیید | نام مشکوک |
