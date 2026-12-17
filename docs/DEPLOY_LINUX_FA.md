# انتقال MPP به سرور لینوکس (راهنمای گام‌به‌گام)

این راهنما برای انتقال موتور MPP از کامپیوتر ویندوزی مالک به یک سرور لینوکسی است
که همیشه روشن است. اگر سرور **ویندوز** است، این بسته به کار نمی‌آید؛ از
[`INSTALL_WINDOWS.md`](../INSTALL_WINDOWS.md) استفاده کنید.

بستهٔ استقرار در این پوشه‌هاست:

| فایل | کار |
|---|---|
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

## ۸. عیب‌یابی سریع

| نشانه | احتمال | کار |
|---|---|---|
| سرویس بلافاصله ری‌استارت می‌شود | `MPP_MASTER_KEY` در `.env` نیست/غلط است | `journalctl -u mpp -n 50`؛ گام ۵ را تکرار کنید |
| خطای `master key is stored in plaintext` | کلید فقط در فایل است و fallback خاموش است | کلید را در `.env` بگذارید یا `allow_plaintext_fallback = true` کنید |
| `required local tunnel listener is not reachable` | حالت پروکسی روشن است ولی تونل محلی بالاست نیست | یا تونل را بالا بیاورید یا `prepare_settings.py` را در حالت direct اجرا کنید |
| `cloud sync failed` | سرور به Cloudflare نمی‌رسد یا راز ابر غلط است | `mpp cloud check` و `curl https://.../health` |
| ربات جواب نمی‌دهد | موتور ویندوز هنوز روشن است و با سرور رقابت می‌کند | موتور ویندوز را خاموش کنید؛ `systemctl status mpp` و لاگ را ببینید |
| `database is locked` | دو نمونه هم‌زمان | فقط `mpp.service` را روشن نگه دارید؛ نسخهٔ دستی را ببندید |
