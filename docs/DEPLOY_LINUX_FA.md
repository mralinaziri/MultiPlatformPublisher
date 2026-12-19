# انتقال MPP به سرور لینوکس (راهنمای گام‌به‌گام)

این راهنما برای انتقال موتور MPP از کامپیوتر ویندوزی مالک به یک سرور لینوکسی است
که همیشه روشن است. اگر سرور **ویندوز** است، این بسته به کار نمی‌آید؛ از
[`INSTALL_WINDOWS.md`](../INSTALL_WINDOWS.md) استفاده کنید.

دو مسیر پشتیبانی می‌شود:

- **VPS/سرور لینوکسی با SSH و systemd** — بخش‌های ۱ تا ۷ و ۹ (`deploy/linux/`).
- **پنل هاست Pterodactyl بدون SSH/systemd** (مثل پلن Node مالک با ۵۱۲MB رم و ۱GB دیسک) — بخش ۸ (`deploy/panel/`).

---

## ۰. پنل هاست پایتونی — راه سریع (Runtime / Database / Name)

اگر پنل فقط **Runtime**، **Database** و **Name** می‌پرسد، همین جدول را پر کن:

| فیلد پنل | مقدار | چرا |
|---|---|---|
| Runtime | **Python 3.12** (یا 3.11) | برنامه Python 3.11+ می‌خواهد؛ `start-panel.sh` هم پایتون محلی می‌سازد |
| Database | **PostgreSQL** | انتخاب پنل اجباری است، ولی برنامه فقط SQLite دارد. PostgreSQL را انتخاب کن تا بعداً مهاجرت SQLAlchemy ساده‌تر باشد؛ **به آن وصل نمی‌شویم** و داده‌ای داخلش نمی‌رود |
| Name | هر نامی، مثلاً `mpp-forwarder` | فقط برچسب پنل است |

> **دیتابیس برنامه عوض نمی‌شود:** همیشه SQLite در `MPP_DATA_DIR/mpp.db` (پیش‌فرض `data/mpp.db`) است. `start-panel.sh` مسیر `MPP_DB_URL` را روی همین SQLite ثابت می‌کند و متغیرهای DB پنل (مثل `DATABASE_URL`) را نادیده می‌گیرد. `MPP_DB_URL` را در پنل ست نکن.

### فایل‌هایی که آپلود می‌شوند

1. `mpp-panel-bundle.tar.gz` — بستهٔ سبک ساخته‌شده با `scripts/linux/make_server_bundle.py --profile panel` (کد، `requirements.txt` پین‌شده، `deploy/`، تنظیمات direct، دیتابیس سازگار و `.env` ابر).
2. `mpp-key-escrow.json` — فقط اگر `MPP_MASTER_KEY` را در Variables پنل وارد نمی‌کنی. فایل escrow با `mpp.exe key-export` روی ویندوز ساخته می‌شود. روی Desktop مالک، فایل `mpp-key-escrow-passphrase.txt` گذرواژهٔ همین فایل را دارد؛ آن را فقط در `MPP_ESCROW_PASSPHRASE` پنل (موقت) وارد کن و بعد هر دو فایل را پاک کن.

بستهٔ `mpp-panel-bundle.tar.gz` را در File Manager پنل (پوشهٔ اصلی، معمولاً `/home/container`) آپلود کن، روی آن **Unarchive** بزن و بعد فایل tar.gz را حذف کن. اگر پوشهٔ `app/` ساخته شد، `mpp-key-escrow.json` را **داخل همان پوشهٔ `app/`** آپلود کن (کنار `.env`؛ اسکریپت نسخهٔ کنار پوشه را هم پیدا می‌کند) و Start Command را با `app/` بنویس.

### Start Command دقیق

```bash
bash deploy/panel/start-panel.sh
```

(اگر محتوا داخل پوشهٔ `app/` است: `bash app/deploy/panel/start-panel.sh`)

این اسکریپت در هر Start: Python/venv و وابستگی‌های پین‌شده را آماده می‌کند، `settings.toml` را direct می‌کند، `mpp serve --confirm-live` را اجرا می‌کند (موتور ربات + پنل وب + `/health` در یک پروسه) و اگر پروسه کرش کند با backoff دوباره بالا می‌آورد. پنل هم خودش بعد از خروج اسکریپت دوباره Start می‌زند.

> اگر دیتابیس **خالی و تازه** باشد، فوروارد واقعی تا تأیید مالک متوقف است (پیام `publication is paused until the manager approves the first real run`). در آن حالت در پنل مدیریت دکمهٔ Arm را بزن یا در کنسول `MPP_ROOT=/app .venv/bin/python -m mpp arm` را اجرا کن. بستهٔ انتقالی دیتابیس زندهٔ ویندوز از قبل armed است و این مرحله لازم ندارد.

### متغیرهایی که در Variables پنل ست می‌شوند (فقط نام؛ مقدار واقعی را در پنل وارد کن)

| متغیر | مقدار لازم | توضیح |
|---|---|---|
| `MPP_WEB_TOKEN` | یک رشتهٔ تصادفی حداقل ۱۶ نویسه | **اجباری** برای پنل وب روی آدرس عمومی؛ ورود به `/` با همین توکن است و هیچ‌وقت چاپ نمی‌شود |
| `MPP_MASTER_KEY` | ۶۴ نویسه hex | کلید اصلی؛ جایگزین escrow. اگر ست شود، فایل escrow لازم نیست |
| `MPP_CLOUD_URL` | آدرس Worker | همان مقدار ویندوز (در `.env` بسته هم هست) |
| `MPP_ENGINE_SECRET` | راز موتور | همان مقدار ویندوز |
| `MPP_CLOUD_ADMIN_TOKEN` | توکن مدیر ابر | همان مقدار ویندوز |
| `MPP_DATA_DIR` | مثلاً `/home/container/data` | اختیاری؛ مسیر پایدار داده، رسانه و بکاپ |
| `MPP_WEB_HOST` | `0.0.0.0` | اختیاری؛ پیش‌فرض اسکریپت همین است |
| `MPP_WEB_PORT` | خالی = `PORT` پنل یا `8765` | فقط اگر پورت پنل را دستی می‌دهی |
| `MPP_WEB_ENABLED` | `1` (یا `0` برای خاموش‌کردن وب) | اختیاری |
| `MPP_TELEGRAM_PROXY` | خالی | سرور خارج از ایران مستقیم وصل می‌شود |

`MPP_DB_URL`، `DATABASE_URL` و هر متغیر دیتابیس دیگر پنل را ست نکن. `MPP_ESCROW_PASSPHRASE` فقط اگر Import خودکار escrow در کنسول ممکن نبود، موقتاً ست می‌شود و بعد حذف می‌شود.

### بررسی سالم بودن

- در کنسول پنل خطوط `health: http://.../health`، `dashboard: http://.../`، `hybrid engine started` و `cloud sync ok` را ببین.
- `/health` نیازی به توکن ندارد و باید `200` با `"ok": true` بدهد (از داخل کنسول: `curl -s http://127.0.0.1:${PORT:-8765}/health`؛ اگر پنل آدرس عمومی می‌دهد: `https://<آدرس-پنل>/health`). اگر `503` بود، `status` را بخوان: `engine_heartbeat_stale` یعنی موتور هنوز heartbeat ننوشته یا گیر کرده؛ `database_unavailable` یعنی دیتابیس خراب است.
- پنل مدیریت: آدرس عمومی پنل را در مرورگر باز کن، توکن `MPP_WEB_TOKEN` را در صفحهٔ ورود وارد کن. بدون توکن، `/` و `/api/*` و `/metrics` دسترسی نمی‌دهند.
- فایل `data/engine-alive.json`: باید `"stalled": false` و `updated_at` تازه باشد. لاگ کامل: `logs/mpp.log`.
- در تلگرام از حساب مالک به `@alinaziribot` دستور `/help` بفرست.

### بکاپ روی پنل

- بکاپ خودکار/دستی برنامه در `data/backups/` (یا `MPP_DATA_DIR/backups/`) ساخته می‌شود؛ فایل‌های `*.db` و `*.enc` آن را دوره‌ای از File Manager پنل دانلود کن.
- قبل از هر آپدیت، کل پوشهٔ `data/` (دیتابیس + `media` + `branding` + `engine-id.txt`) و `.env` را دانلود کن. بدون `MPP_MASTER_KEY` یا escrow، توکن‌های رمزنگاری‌شدهٔ داخل دیتابیس خوانده نمی‌شوند.
- روی VPS با systemd، بکاپ روزانه در `/var/backups/mpp` ساخته می‌شود (بخش ۶).

### نکتهٔ امنیتی پنل وب

قبلاً `/` بدون ورود کوکی مدیریتی می‌داد. الان اگر `MPP_WEB_TOKEN` تنظیم باشد، `/` اول صفحهٔ ورود نشان می‌دهد و کوکی فقط بعد از توکن درست ست می‌شود. `start-panel.sh` روی آدرس غیرلوکال بدون توکن بالا نمی‌آید. توکن را در چت، اسکرین‌شات یا لاگ نفرست.

---

بستهٔ استقرار در این پوشه‌هاست:

| فایل | کار |
|---|---|
| `deploy/panel/start-panel.sh` + `requirements.txt` | اجرای MPP در کنسول پنل (ساخت venv، نصب وابستگی‌های سبک، حالت direct، استارت موتور) |
| `deploy/linux/install.sh` | نصب پایتون/وابستگی‌ها، کاربر و سرویس systemd، تایمر بکاپ |
| `deploy/linux/mpp.service` | سرویس همیشگی با ری‌استارت خودکار بعد از کرش و بوت |
| `deploy/linux/mpp-backup.service` / `.timer` + `backup.sh` | بکاپ روزانهٔ ۰۳:۳۰ در `/var/backups/mpp` |
| `deploy/linux/prepare_settings.py` | تنظیم مستقیم یا پروکسی در `config/settings.toml` |
| `deploy/linux/import-key.py` | انتقال کلید اصلی از فایل escrow ویندوز به `.env` سرور |
| `deploy/linux/check-network.sh` | تشخیص اینکه سرور مستقیم به تلگرام وصل می‌شود یا پروکسی لازم دارد |
| `deploy/linux/mpp.env.example` | قالب `.env` سرور (فقط نام متغیرها؛ بدون مقدار واقعی) |
| `scripts/linux/make_server_bundle.py` | ساخت یک `tar.gz` از سورس + دیتابیس زنده + تنظیمات |

---

## ۱. الان MPP چطور اجرا می‌شود؟

پیش از این بسته، **هیچ** فایل استقرار لینوکسی در مخزن نبود: نه Dockerfile، نه
unit سیستمی، نه اسکریپت `.sh`. تنها مستند استقرار
[`docs/operations/deployment.md`](operations/deployment.md) بود که فقط مسیر ویندوز را
توضیح می‌دهد (بخش «استقرار Cloud» آن هم کهنه است؛ Worker اکنون مستقر است).

امروز روی ویندوز این‌طور کار می‌کند:

- موتور: `mpp.exe run --confirm-live` از
  `C:\Users\ali\AppData\Local\MultiPlatformPublisher`، که Task Scheduler
  (`MultiPlatformPublisher-Engine`) و اسکریپت `mpp-autostart.ps1` آن را بالا می‌آورند.
- دیتابیس: SQLite در `data\mpp.db` (حالت WAL).
- کلید رمزنگاری توکن‌ها: `data\keys\master.key` که با **DPAPI ویندوز** قفل است و روی
  لینوکس باز نمی‌شود؛ به همین دلیل کلید با `mpp key-export` به یک فایل escrow
  رمزگذاری‌شده با گذرواژه تبدیل و روی سرور وارد `.env` می‌شود.
- شبکه/پروکسی: چون اینترنت ویندوز فیلتر است، همهٔ درخواست‌های Bot API از پروکسی
  محلی v2rayN روی `127.0.0.1:10808` می‌گذرند (`[telegram] proxy_url` و
  `[proxy] enabled=true required=true`).
- لایهٔ ابر: Worker روی Cloudflare (`https://mpp-hybrid.alinaziri1381.workers.dev`)
  وب‌هوک ربات‌ها را نگه می‌دارد و موتور با `MPP_ENGINE_SECRET` همگام می‌شود.
- لاگ: `logs\mpp.log`.

---

## ۲. سرور چه چیزی لازم دارد؟

> اگر سرور یک **پنل هاست** است (بدون SSH و systemd) به بخش ۸ بروید؛ آن بخش برای پلن ۵۱۲MB/۱GB مالک نوشته شده است.

- Ubuntu 22.04/24.04 یا Debian 12، ۶۴ بیتی (پیشنهاد: Ubuntu 24.04 که Python 3.12 دارد).
- Python **3.11 یا بالاتر** (روی Ubuntu 22.04 باید `python3.11` و `python3.11-venv` از
  deadsnakes نصب شود).
- حدود ۱ GB رم و ۲ GB فضای خالی (به‌علاوهٔ فضای بکاپ روزانه).
- دسترسی اینترنتی خروجی روی پورت ۴۴۳ به `api.telegram.org`،
  `mpp-hybrid.alinaziri1381.workers.dev` و `pypi.org` (برای نصب وابستگی‌ها).
- دسترسی SSH با کاربر `root` یا کاربری با `sudo`.

### پروکسی: پاسخ صریح

- **سرور معمولاً خارج از ایران است** و `api.telegram.org` را **مستقیم** می‌بیند.
  در این حالت پروکسی ویندوز (`127.0.0.1:10808`) **لازم نیست و نباید تنظیم شود**؛
  اگر تنظیم شود، موتور fail-closed می‌شود و هیچ پیامی نمی‌فرستد. اسکریپت
  `prepare_settings.py` در حالت پیش‌فرض (direct) پروکسی را خاموش و `proxy_url` را
  خالی می‌کند و `require_vpn_isolation` را `false` می‌گذارد. همگام‌سازی با Worker
  هم مستقیم انجام می‌شود.
- **اگر سرور داخل ایران است یا شبکه‌اش تلگرام را فیلتر می‌کند**، به یک تونل محلی روی
  خود سرور نیاز است: `xray` یا `sing-box` را نصب کنید، پروفایل مالک را بدهید تا یک
  شنوندهٔ SOCKS5 روی `127.0.0.1:10808` بسازد، سپس:
  ```bash
  sudo /opt/mpp/.venv/bin/python /opt/mpp/deploy/linux/prepare_settings.py \
      --mode proxy --proxy-url socks5h://127.0.0.1:10808 /opt/mpp/config/settings.toml
  # و در /opt/mpp/.env:
  # MPP_TELEGRAM_PROXY=socks5h://127.0.0.1:10808
  ```
  در این حالت موتور fail-closed است: اگر شنوندهٔ محلی بالا نباشد ارسال متوقف می‌ماند
  (مانند ویندوز). `check-network.sh` در پایان می‌گوید کدام حالت لازم است.
- پروکسی MTProto تلگرام (`tg://proxy`) برای Bot API کار نمی‌کند؛ فقط SOCKS5 یا
  HTTP/HTTPS.
- کانفیگ‌های `config/proxy/` ویندوز به‌طور پیش‌فرض در بسته نمی‌آیند (راز دارند)؛
  فقط اگر همان پروفایل را روی سرور هم می‌خواهید، بسته را با `--with-tunnel` بسازید.

---

## ۳. مرحله‌به‌مرحله (روی ویندوز → روی سرور)

### گام ۱ — روی ویندوز: ساخت فایل کلید (escrow)

در PowerShell، در پوشهٔ نصب زنده:

```powershell
cd "$env:LOCALAPPDATA\MultiPlatformPublisher"
.\mpp.exe key-export "$env:USERPROFILE\Desktop\mpp-key-escrow.json"
```

یک گذرواژهٔ حداقل ۱۰ نویسه‌ای وارد کنید و جای امن نگه دارید. این فایل + گذرواژه
جای `master.key` را روی سرور می‌گیرند. (فایل escrow در مخزن گیت نیست.)

### گام ۲ — روی ویندوز: ساخت بستهٔ استقرار

```powershell
cd "E:\Work\فوروارد تلگرام"
.\.venv\Scripts\python.exe scripts\linux\make_server_bundle.py `
    --out "$env:USERPROFILE\Desktop\mpp-server-bundle.tar.gz"
```

اسکریپت به‌طور خودکار از `%LOCALAPPDATA%\MultiPlatformPublisher` می‌خواند و داخل
بسته می‌گذارد:

- `app/` سورس پروژه بدون `.git`، `.venv`، تست‌ها، `cloud/` و خروجی بیلد؛
- `app/data/mpp.db` نسخهٔ سازگار دیتابیس (با SQLite Online Backup، حتی وقتی موتور
  روشن است) به‌همراه `media/storage`، `branding`، `ops`، `receipts` و `engine-id.txt`؛
- `app/config/settings.toml` و `app/.env` (رازهای Cloudflare).

عمداً داخل بسته **نیست**: `data/keys/master.key` (DPAPI)، `data/backups`، لاگ‌ها،
`engine-alive.json` و باینری‌های ویندوزی. اگر `.env` در نصب زنده نبود، فایل را از
قالب `deploy/linux/mpp.env.example` بسازید و مقادیر `MPP_CLOUD_URL`،
`MPP_ENGINE_SECRET` و `MPP_CLOUD_ADMIN_TOKEN` را از ویندوز کپی کنید.

### گام ۳ — آپلود به سرور

با روشی که برای سرور دارید (مثلاً `scp` با رمز یا کلید SSH):

```powershell
scp "$env:USERPROFILE\Desktop\mpp-server-bundle.tar.gz" `
    "$env:USERPROFILE\Desktop\mpp-key-escrow.json" root@SERVER_IP:/root/
```

رمز یا کلید SSH را در چت نفرستید؛ فقط نام روش را بگویید (بخش ۷).

### گام ۴ — روی سرور: استخراج و نصب

```bash
sudo mkdir -p /opt/mpp
sudo tar -xzf ~/mpp-server-bundle.tar.gz -C /opt/mpp --strip-components=1
sudo bash /opt/mpp/deploy/linux/install.sh
```

`install.sh` بسته‌های لازم را نصب می‌کند، کاربر سیستمی `mpp` را می‌سازد،
virtualenv را در `/opt/mpp/.venv` می‌سازد و وابستگی‌ها را نصب می‌کند، سرویس
`mpp.service` را فعال می‌کند و تایمر بکاپ روزانه را روشن می‌کند. سرویس را هنوز شروع
نمی‌کند تا کلید و تنظیمات آماده شود.

### گام ۵ — کلید اصلی را در `.env` بگذارید

```bash
sudo /opt/mpp/.venv/bin/python /opt/mpp/deploy/linux/import-key.py \
    ~/mpp-key-escrow.json /opt/mpp/.env
rm -f ~/mpp-key-escrow.json
```

گذرواژهٔ escrow پرسیده می‌شود. فقط `MPP_MASTER_KEY=<64 hex>` به `.env` اضافه/جایگزین
می‌شود و فقط fingerprint چاپ می‌شود. بعد از این، فایل escrow را حذف کنید.

### گام ۶ — بررسی شبکه و انتخاب حالت پروکسی

```bash
sudo bash /opt/mpp/deploy/linux/check-network.sh
```

- اگر خروجی `Telegram is reachable DIRECTLY` بود (حالت معمول سرور خارج از ایران):
  ```bash
  sudo /opt/mpp/.venv/bin/python /opt/mpp/deploy/linux/prepare_settings.py \
      /opt/mpp/config/settings.toml
  ```
- اگر `Telegram is NOT reachable directly` بود: ابتدا تونل محلی روی سرور را بالا
  بیاورید (بخش ۲) و سپس حالت `--mode proxy --proxy-url socks5h://127.0.0.1:10808`
  را اجرا کنید و `MPP_TELEGRAM_PROXY=socks5h://127.0.0.1:10808` را در `.env` بگذارید.
- در هر دو حالت، اگر `WARNING: the Cloudflare Worker is not reachable` دیدید، خروجی
  پورت ۴۴۳ سرور به Cloudflare را بررسی کنید.

### گام ۷ — شروع سرویس

```bash
sudo chown -R mpp:mpp /opt/mpp
sudo chmod 600 /opt/mpp/.env /opt/mpp/config/settings.toml
sudo systemctl start mpp
```

اگر بعداً این فایل‌ها را عوض کردید: `sudo systemctl restart mpp`.

---

## ۴. چه پورتی باز شود؟

- **فقط پورت SSH (معمولاً ۲۲) برای ورود شما.** MPP هیچ پورت ورودی لازم ندارد؛ همهٔ
  اتصال‌ها خروجی هستند (۴۴۳ به تلگرام، Cloudflare و PyPI).
- پورت `10808` (پروکسی) فقط در حالت پروکسی و فقط روی `127.0.0.1` خود سرور است؛ از
  بیرون باز نمی‌شود.
- داشبورد وب `mpp dashboard` روی `127.0.0.1:8765` است و **نباید** روی اینترنت باز شود.
  برای دیدنش از ویندوز، تونل SSH بسازید:
  ```powershell
  ssh -L 8765:127.0.0.1:8765 root@SERVER_IP
  ```
  و در همان نشست سرور: `sudo -u mpp /opt/mpp/.venv/bin/python -m mpp dashboard`.

---

## ۵. چطور مطمئن شویم ربات‌ها آنلاین‌اند؟

```bash
systemctl status mpp --no-pager
journalctl -u mpp -n 100 --no-pager
cat /opt/mpp/data/engine-alive.json      # باید stalled: false و زمان تازه باشد
tail -n 50 /opt/mpp/logs/mpp.log
cd /opt/mpp && sudo -u mpp .venv/bin/python -m mpp status
cd /opt/mpp && sudo -u mpp .venv/bin/python -m mpp cloud check
cd /opt/mpp && sudo -u mpp .venv/bin/python -m mpp cloud status
```

نشانه‌های سالم بودن در لاگ:

- `hybrid engine started`
- `cloud sync ok: 6 bot(s) …`
- `answers through the cloud webhook` (برای ربات‌ها)

سپس در تلگرام از حساب مالک به `@alinaziribot` دستور `/help` بفرستید؛ باید راهنما و
فهرست دستورها بیاید.

> **مهم:** بعد از اینکه سرور درست کار کرد، موتور ویندوز را خاموش و از Task Scheduler
> غیرفعال کنید تا دو موتور هم‌زمان یک صف را پردازش نکنند. تا قبل از تأیید سرور،
> موتور ویندوز را روشن نگه دارید (دو موتور هم‌زمان توصیه نمی‌شود).

---

## ۶. دیتابیس، بکاپ و بازیابی روی سرور

- مسیر دیتابیس: `/opt/mpp/data/mpp.db` (همان مسیر نسبی `sqlite:///data/mpp.db` در
  `config/settings.toml`).
- بکاپ خودکار روزانه ساعت ۰۳:۳۰ (به وقت سرور) در `/var/backups/mpp/mpp-YYYYmmdd-HHMMSS.tar.gz`؛
  ۱۴ نسخهٔ آخر نگه داشته می‌شود. هر آرشیو شامل `mpp.db`، `.env` (کلید اصلی و رازهای
  ابر)، `settings.toml` و `config/proxy` است؛ **حاوی راز است** — پوشه `0700` و فایل
  `0600` است، و یک نسخه را روی ماشین دیگر نگه دارید.
- اجرای دستی بکاپ: `sudo /usr/local/bin/mpp-backup.sh`
- بازیابی:
  ```bash
  sudo systemctl stop mpp
  sudo mkdir -p /root/restore && sudo tar -xzf /var/backups/mpp/mpp-YYYYmmdd-HHMMSS.tar.gz -C /root/restore
  sudo cp /root/restore/mpp.db /opt/mpp/data/mpp.db
  sudo rm -f /opt/mpp/data/mpp.db-wal /opt/mpp/data/mpp.db-shm
  sudo chown -R mpp:mpp /opt/mpp/data
  sudo systemctl start mpp
  ```
- کلید اصلی را گم نکنید: بدون `MPP_MASTER_KEY` (در `.env` یا فایل escrow)، توکن
  ربات‌ها و اطلاعات مشتریان در دیتابیس قابل خواندن نیستند.

---

## ۷. چه اطلاعاتی از علی لازم است؟

برای ادامه فقط این‌ها را بگویید (رمز، کلید خصوصی یا گذرواژهٔ SSH را **در چت نفرستید**):

1. سیستم‌عامل سرور و نسخه‌اش (مثلاً Ubuntu 24.04 یا Windows Server).
2. آدرس IP عمومی سرور.
3. آیا SSH دارد؟ نام کاربر لاگین (مثل `root` یا `ubuntu`) و پورت SSH (معمولاً ۲۲).
4. روش ورود: رمز عبور یا کلید SSH (فقط بگویید کدام؛ خودتان در ترمینال وارد کنید).
5. سرور داخل ایران است یا خارج از ایران؟ (برای تصمیم پروکسی)
6. اگر پنل مدیریت سرور دارید، آیا پورت ۲۲ برای IP شما باز است؟

---

## ۸. پنل هاست Pterodactyl (بدون SSH و systemd)

مشخصات سروری که علی خریده: `78.154.103.30:13182`، پلن **Node**، نود `FREE-EU-RO-25`
(رومانی/اروپا)، ۵۱۲ MB رم، ۱ GB دیسک، CPU 35%، بدون SSH/systemd و فقط کنسول و
فایل‌منیجر و Startup Command. این پنل معمولاً **Pterodactyl** است.

### آیا با ۵۱۲ MB رم و ۱ GB دیسک می‌شود؟

بله، با **بستهٔ سبک پنل** (`--profile panel`). PyInstaller، PySide6، yt-dlp، تست‌ها و
مستندات در این بسته نیستند.

| جزء | حجم تقریبی |
|---|---|
| فایل دانلودی `mpp-panel-bundle.tar.gz` | حدود ۵ MB |
| سورس استخراج‌شده (`mpp/`، `deploy/`، `config/`، `data/`) | حدود ۲۰ MB (دیتابیس ۸ MB + branding ۱٫۵ MB + کد ۹ MB) |
| وابستگی‌های runtime در `.venv` (`SQLAlchemy`, `telethon`, `cryptography`, `httpx`, `dotenv`, `PySocks`) | حدود ۷۰ MB (بدون cache) |
| اگر پایتون سیستمی نباشد و `uv` پایتون ۳٫۱۲ دانلود کند | حدود ۱۰۰ تا ۱۵۰ MB اضافه |
| بکاپ/لاگ (با چرخش) | چند ده MB |
| **مجموع معمول** | **حدود ۱۰۰ تا ۳۰۰ MB از ۱ GB** |

رم: موتور زندهٔ ویندوز الان حدود ۴۶ MB است؛ روی لینوکس با ۶ ربات معمولاً ۶۰ تا
۱۲۰ MB می‌شود. نصب اولیهٔ وابستگی‌ها (`pip`) می‌تواند چند ثانیه تا ۳۰۰ MB اوج بگیرد؛
۵۱۲ MB کافی است، ولی اگر پنل وسط نصب پروسه را از رم خارج کرد، یک بار دیگر Start
بزنید (بسته‌ها نصب‌شده می‌مانند) یا پلن را موقتاً بالاتر ببرید. CPU 35% برای فوروارد
و پولینگ سبک کافی است.

### گام ۱ — روی ویندوز: ساخت بستهٔ پنل و فایل کلید

```powershell
cd "$env:LOCALAPPDATA\MultiPlatformPublisher"
.\mpp.exe key-export "$env:USERPROFILE\Desktop\mpp-key-escrow.json"

cd "E:\Work\فوروارد تلگرام"
.\.venv\Scripts\python.exe scripts\linux\make_server_bundle.py --profile panel `
    --out "$env:USERPROFILE\Desktop\mpp-panel-bundle.tar.gz"
```

بستهٔ پنل شامل این‌هاست: `app/mpp/`، `app/deploy/` (شامل `deploy/panel/` و
`deploy/linux/import-key.py`)، `app/config/settings.toml` که **از قبل روی حالت direct
(بدون پروکسی) تنظیم شده**، `app/.env` (رازهای ابر)، و دیتابیس `app/data/mpp.db`
(کپی سازگار با Online Backup، حتی وقتی موتور ویندوز روشن است) به‌همراه `branding`،
`ops`، `receipts` و `engine-id.txt`. `master.key` ویندوزی (DPAPI) و بکاپ‌ها و لاگ‌ها
داخل بسته نیستند. مسیر `config/proxy` هم منتقل نمی‌شود.

### گام ۲ — آپلود در فایل‌منیجر پنل

در پنل، فایل‌منیجر سرور را باز کنید (پوشهٔ اصلی معمولاً `/home/container`):

1. `mpp-panel-bundle.tar.gz` و `mpp-key-escrow.json` را آپلود کنید.
2. روی بسته دکمهٔ **Unarchive** را بزنید (یا در کنسول `tar -xzf mpp-panel-bundle.tar.gz --strip-components=1`).
   - اگر Unarchive پوشهٔ `app/` ساخت، در همهٔ مسیرهای زیر `app/` را جلوی مسیر بگذارید
     (و Startup Command را `bash app/deploy/panel/start-panel.sh` بگذارید).
   - اگر با `--strip-components=1` استخراج شد، فایل‌ها در ریشه‌اند و Startup Command
     می‌شود `bash deploy/panel/start-panel.sh`.
3. بعد از استخراج، خود فایل `mpp-panel-bundle.tar.gz` را حذف کنید تا دیسک کم نیاید.

### گام ۳ — دستور استارت در پنل

فیلد **Startup Command** پنل را روی این بگذارید (فیلد Port را دست نزنید):

```
bash deploy/panel/start-panel.sh
```

`start-panel.sh` در هر Start این کارها را انجام می‌دهد:

1. پایتون ۳٫۱۱ یا بالاتر را پیدا می‌کند: اول `python3` سیستم، بعد `.venv` موجود؛
   اگر هیچ‌کدام نبود با ابزار تک‌فایلی `uv` یک پایتون ۳٫۱۲ محلی در همان پوشه نصب
   می‌کند (حدود ۱۰۰ MB).
2. وابستگی‌های سبک را در `.venv` نصب می‌کند (یک بار؛ با hash فقط وقتی `requirements.txt`
   عوض شود تکرار می‌شود).
3. `config/settings.toml` را روی حالت **direct** می‌گذارد: `proxy_url = ""`،
   `[proxy] enabled=false required=false`، `require_vpn_isolation=false`.
4. اگر `MPP_MASTER_KEY` در `.env` نباشد و `mpp-key-escrow.json` کنار فایل‌ها باشد،
   به‌صورت خودکار آن را وارد می‌کند. اگر کنسول پنل اجازهٔ پرسیدن گذرواژه را نداد،
   متغیر موقت `MPP_ESCROW_PASSPHRASE` را در Variables پنل بگذارید، یک بار Start
   بزنید و بعد حذفش کنید.
5. موتور، پنل وب و `/health` را در پیش‌زمینه اجرا می‌کند: `python -m mpp serve --confirm-live`
   زیر یک حلقهٔ supervisor با ری‌استارت خودکار؛ کنسول پنل لاگ را نشان می‌دهد و پنل هم
   بعد از خروج اسکریپت دوباره آن را بالا می‌آورد.

اگر پنل تصویر (egg/image) **Node** دارد و پایتون ندارد: `start-panel.sh` خودش با `uv`
پایتون را نصب می‌کند، به شرطی که `curl` در تصویر باشد. اگر `curl` نبود، یکی از این
راه‌ها:

- در پنل تصویر/egg را به Python 3.11 یا 3.12 عوض کنید (بهترین راه).
- فایل اجرایی `uv` لینوکسی (x86_64) را روی ویندوز دانلود و در `.tools/bin/uv` آپلود
  کنید و `chmod +x .tools/bin/uv` بزنید.
- اگر پنل اجازهٔ هیچ باینری/نصب پکیجی نمی‌دهد، این هاست برای MPP مناسب نیست؛ به VPS
  لینوکسی با SSH (بخش‌های ۱ تا ۷) یا تغییر image پنل به Python نیاز دارید.

### پروکسی و پورت در پنل

- سرور در اروپا (رومانی) است، پس **پروکسی لازم نیست**. بسته از قبل direct است و
  `start-panel.sh` هر بار direct را اعمال می‌کند. `MPP_TELEGRAM_PROXY` را در `.env`
  خالی بگذارید. (اگر روزی خواستید proxy را دستی رد کنید: `MPP_PANEL_MODE=keep`.)
- MPP هیچ پورت ورودی نمی‌خواهد؛ فقط خروجی ۴۴۳ به `api.telegram.org`،
  `mpp-hybrid.alinaziri1381.workers.dev` و `pypi.org`/`astral.sh`/`github.com` برای نصب.
  پورتی که پنل می‌دهد را باز نکنید و داشبورد ۸۷۶۵ را در پنل اجرا نکنید.

### دیتابیس و کلید اصلی در پنل

- دیتابیس: همان `data/mpp.db` داخل بسته (یا `app/data/mpp.db`)؛ نیازی به تنظیم جدا نیست.
- کلید: `master.key` ویندوز با DPAPI قفل است و روی لینوکس باز نمی‌شود. مسیر درست،
  فایل escrow از `mpp.exe key-export` است که در گام ۲ آپلود می‌شود و در گام ۳ در
  `.env` به `MPP_MASTER_KEY=<64 hex>` تبدیل می‌شود. بعد از موفقیت، `mpp-key-escrow.json`
  را از فایل‌منیجر حذف کنید.
- اگر خواستید دستی وارد کنید (بعد از یک بار Start که `.venv` ساخته شد) Startup Command
  را موقتاً این بگذارید، Start بزنید، بعد برگردانید:
  ```
  .venv/bin/python deploy/linux/import-key.py mpp-key-escrow.json .env
  ```

### بررسی آنلاین‌بودن در پنل

- کنسول پنل باید خط‌های `hybrid engine started`، `cloud sync ok: 6 bot(s) …` و
  `answers through the cloud webhook` را نشان بدهد.
- در فایل‌منیجر، `data/engine-alive.json` را باز کنید: باید `"stalled": false` و زمان
  تازه باشد. لاگ کامل در `logs/mpp.log` است.
- از حساب مالک به `@alinaziribot` دستور `/help` بفرستید؛ باید راهنما بیاید.
- اگر ربات قبلاً روی وب‌هوک ابر بود، همان Worker جواب‌ها را به موتور تازه می‌دهد؛
  نیازی به تغییر تنظیمات Cloudflare نیست.

### تعارض با موتور ویندوز — قبل از Start روی پنل

**قبل از اولین Start روی پنل، موتور ویندوز را کامل خاموش کنید.** دو موتور هم‌زمان
با یک توکن و یک صف/وب‌هوک ابر کار نمی‌کنند و ممکن است پیام تکراری بفرستند یا همگام‌سازی
را خراب کنند:

```powershell
# موتور را ببندید
Get-Process -Name mpp -ErrorAction SilentlyContinue | Stop-Process -Force
# جلوگیری از بالا آمدن دوباره بعد از ری‌استارت ویندوز
# (شامل MultiPlatformPublisher-Engine، MPP-Autostart و watchdog)
Get-ScheduledTask | Where-Object { $_.TaskName -match '^(MultiPlatformPublisher-|MPP-)' } |
    Disable-ScheduledTask
```

برای روشن‌کردن دوباره در صورت نیاز، همان وظیفه‌ها را با `Enable-ScheduledTask` برگردانید.

- اگر خواستید اول سرور را تست کنید، موتور ویندوز را خاموش کنید و به‌جایش `mpp.exe`
  را دوباره روشن نکنید؛ بعد از تأیید سرور، ویندوز را خاموش نگه دارید.
- دیتابیس ویندوز (`%LOCALAPPDATA%\MultiPlatformPublisher\data`) و فایل escrow را
  به‌عنوان نسخهٔ پشتیبان نگه دارید.
- داخل سرور، قفل `data/mpp.lock` (flock) از دوش نمونه در همان پوشه جلوگیری می‌کند و
  پنل هم فقط یک پروسه دارد؛ ولی این قفل دو ماشین جدا را هماهنگ نمی‌کند — برای همین
  خاموش‌کردن ویندوز لازم است.

## ۹. عیب‌یابی سریع

| نشانه | احتمال | کار |
|---|---|---|
| سرویس بلافاصله ری‌استارت می‌شود | `MPP_MASTER_KEY` در `.env` نیست/غلط است | `journalctl -u mpp -n 50`؛ گام ۵ را تکرار کنید |
| خطای `master key is stored in plaintext` | کلید فقط در فایل است و fallback خاموش است | کلید را در `.env` بگذارید یا `allow_plaintext_fallback = true` کنید |
| `required local tunnel listener is not reachable` | حالت پروکسی روشن است ولی تونل محلی بالاست نیست | یا تونل را بالا بیاورید یا `prepare_settings.py` را در حالت direct اجرا کنید |
| `cloud sync failed` | سرور به Cloudflare نمی‌رسد یا راز ابر غلط است | `mpp cloud check` و `curl https://.../health` |
| ربات جواب نمی‌دهد | موتور ویندوز هنوز روشن است و با سرور رقابت می‌کند | موتور ویندوز را خاموش کنید؛ `systemctl status mpp` و لاگ را ببینید |
| `database is locked` | دو نمونه هم‌زمان | فقط `mpp.service` را روشن نگه دارید؛ نسخهٔ دستی را ببندید |
| (پنل) `ERROR: MPP_MASTER_KEY is missing` | escrow آپلود یا وارد نشده | `mpp-key-escrow.json` را در همان پوشهٔ `app/` بگذارید و Start بزنید؛ یا `MPP_ESCROW_PASSPHRASE` موقت |
| (پنل) `no Python 3.11+ found` | image پنل Node است و `uv` هم نصب نشد | egg/image را Python کنید یا `uv` را در `.tools/bin/uv` آپلود کنید (بخش ۸) |
| (پنل) نصب وابستگی‌ها وسط کار قطع شد | رم/CPU کم یا اینترنت موقت | دوباره Start بزنید؛ نصب از همان `.venv` ادامه می‌یابد |
| (پنل) دو ربات هم‌زمان جواب می‌دهند یا پیام تکراری می‌آید | موتور ویندوز هنوز روشن است | بخش «تعارض با موتور ویندوز» در بخش ۸ |
