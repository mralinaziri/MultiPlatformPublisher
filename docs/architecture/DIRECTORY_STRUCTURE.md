# DIRECTORY_STRUCTURE — ساختار پوشه‌های هدف

**اصل:** هر پوشه یک مسئولیت؛ هیچ فایلی > ۱۰۰۰ خط. مسیرهای امروزی تا پایان
مهاجرت معتبر می‌مانند (بدون شکستن importهای عمومی).

```text
mpp/
├── __main__.py                  # python -m mpp
├── bootstrap/
│   ├── __init__.py
│   ├── container.py             # ساخت و سیم‌کشی سرویس‌ها (از App خارج می‌شود)
│   ├── lifecycle.py             # start/stop، سیگنال‌ها، graceful shutdown
│   ├── settings.py              # AppConfig (از config.py، بدون تغییر env)
│   └── loops.py                 # asyncio tasks: scheduler/collector/maintenance
├── domain/
│   ├── queue/                   # ⟵ mpp/core/queue_manager.py (حفظ، فقط moved)
│   ├── delivery/                # ⟵ mpp/core/delivery_manager.py
│   ├── errors/                  # ⟵ mpp/core/error_policy.py
│   ├── pacing/                  # ⟵ mpp/core/rate_limiter.py
│   ├── gate/                    # ⟵ mpp/customers/gate.py
│   ├── customers/               # service + plans + payments + onboarding
│   ├── cooperation/             # ⟵ mpp/cooperation/
│   ├── content/                 # collectors + formatter + moderation refs
│   ├── routing/                 # ⟵ mpp/routes/
│   └── accounts/                 # bot/user account rules (بدون I/O تلگرام)
├── adapters/
│   ├── telegram/
│   │   ├── bot_api.py           # ⟵ platforms/telegram_bot.py
│   │   ├── mtproto.py           # ⟵ platforms/telegram/user_adapter.py
│   │   ├── session.py           # ⟵ platforms/telegram_session.py
│   │   └── protocol.py          # قرارداد واحد (جای base.py/base_adapter.py/contract.py)
│   ├── bale/  rubika/  instagram/  mock/
├── worker/
│   ├── runner.py                # heartbeat/claim/result/backoff
│   ├── capabilities.py
│   ├── handlers/forward.py, collect.py, media.py, members.py
│   └── recovery.py
├── cloud/
│   ├── client.py                # ⟵ hybrid/client.py
│   ├── protocol.py              # امضا و مدل job
│   └── sync.py                  # ⟵ hybrid/service.py (outbox/inbox)
├── infra/
│   ├── db/                      # connection + migrations + repositories
│   │   ├── connection.py
│   │   ├── migrations.py
│   │   └── repositories/{deliveries,customers,jobs,coop}.py
│   ├── security/                # ⟵ mpp/security/
│   ├── logging/  metrics/  backup/  tunnel/
├── ui/
│   ├── desktop/                 # Tk: pages/ (هر صفحه یک فایل)
│   │   ├── app.py  navigation.py
│   │   └── pages/{dashboard,groups,bots,sessions,customers,plans,
│   │              forwarding,scheduling,cooperation,filters,errors,
│   │              logs,cloud,workers,settings}.py
│   ├── web/                     # کنسول واحد آینده (فاز ۳)
│   └── cli/                     # ⟵ cli.py به گروه‌های فرمان
├── admin/
│   ├── bot.py                   # ربات مدیر (I/O)
│   └── sub_bots.py              # ربات‌های مشتری (I/O)
└── compatibility/               # shimهای موقت برای مسیرهای قدیمی

cloud/                           # کد Cloudflare (جدا از پکیج پایتون)
├── src/
│   ├── index.js                 # router نازک
│   ├── routes/{webhook,engine,admin,health}.js
│   ├── domain/{subscription,jobs,tenants,notify}.js
│   ├── db/{queries,schema}.js
│   └── lib/{crypto,signature,telegram,log}.js
├── migrations/
├── test/                        # node --test + D1 محلی
└── wrangler.jsonc

tests/
├── unit/                        # توابع خالص
├── integration/                 # DB + سرویس
├── adapters/                    # Bot API/MTProto جعلی
├── worker/                      # lease/recovery/offline
├── cloud/                       # worker.test.mjs (node)
└── ui/                          # Tk smoke، a11y
```

## جدول مسئولیت پوشه‌ها

| پوشه | وابسته به | وابسته‌شده از | قاعده |
|---|---|---|---|
| `domain/` | infra/db abstraction | adapters, worker, ui | بدون فراخوانی شبکه/تلگرام |
| `adapters/` | domain types | worker, admin, ui | فقط I/O پلتفرم |
| `worker/` | domain + adapters + cloud | bootstrap | بدون UI |
| `cloud/` | infra/http | worker, ui | بدون DB مستقیم |
| `infra/` | کتابخانه‌ها | همه | بدون منطق کسب‌وکار |
| `ui/` | domain (فقط خواندن/فرمان) | bootstrap | بدون SQL خام |
| `admin/` | domain + adapters | bootstrap | بدون دسترسی مستقیم DB از ویو |
| `bootstrap/` | همه | entry points | تنها جای سیم‌کشی |

## قواعد مهاجرت ساختار

1. جابه‌جایی با `git mv` + حفظ shim در `mpp/compatibility/` برای یک نسخه.
2. هر جابه‌جایی یک commit جدا با تست سبز.
3. هیچ تغییر رفتاری در commit جابه‌جایی مجاز نیست.
4. `mpp/app.py` به `bootstrap/container.py` + `bootstrap/loops.py` می‌شکند؛
   سپس `App` فقط facade نازک می‌ماند (سازگاری برای تست‌ها).

## بودجهٔ اندازه (گیت CI پیشنهادی)

| سنجه | حد |
|---|---|
| فایل پایتون | ≤ ۱۰۰۰ خط (استثنا موقت: مستند در `TECH_DEBT_ALLOWLIST`) |
| تابع | ≤ ۸۰ خط |
| ماژول domain | بدون import از `adapters/` یا `ui/` |
| وابستگی چرخه‌ای | صفر (test: import graph) |
