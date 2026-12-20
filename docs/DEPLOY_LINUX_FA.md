# انتقال MPP به سرور لینوکس (راهنمای گام‌به‌گام)

این راهنما برای انتقال موتور MPP از کامپیوتر ویندوزی مالک به یک سرور لینوکسی است
که همیشه روشن است. اگر سرور **ویندوز** است، این بسته به کار نمی‌آید؛ از
[`INSTALL_WINDOWS.md`](../INSTALL_WINDOWS.md) استفاده کنید.

دو مسیر پشتیبانی می‌شود:

- **VPS/سرور لینوکسی با SSH و systemd** — بخش‌های ۱ تا ۷ و ۹ (`deploy/linux/`).
- **پنل هاست Pterodactyl بدون SSH/systemd** (مثل پلن Node مالک با ۵۱۲MB رم و ۱GB دیسک) — بخش ۸ (`deploy/panel/`).

---

## ۰. پنل Wispbyte — راه سریع قدم‌به‌قدم (۵۱۲MB رم / ۱GB دیسک)

این بخش برای سرور واقعی مالک در Wispbyte است: پلن رایگان `FREE-EU-RO-25`، سقف **۵۱۲MB رم**، **۱GB دیسک** و **۳۵٪ CPU**. سرور از نوع Python است و در پنل تب‌های **Console / Files / SFTP** و دکمهٔ **Start** را دارد.

> ⚠️ **قبل از Start روی سرور، موتور ویندوزی را خاموش کن.**
> `MPP-Autostart` و `MPP-Watchdog` در Task Scheduler ویندوز را غیرفعال کن و مطمئن شو `mpp.exe` دیگر اجرا نمی‌شود. اگر هر دو موتور روی یک کپی از `mpp.db` هم‌زمان کار کنند، یک پست ممکن است **دو بار** ارسال شود. این کار فقط با خود علی است؛ اسکریپت سرور موتور ویندوزی را خاموش نمی‌کند.

اگر پنل هنگام ساخت سرور **Runtime**، **Database** و **Name** می‌پرسد:

| فیلد پنل | مقدار | چرا |
|---|---|---|
| Runtime | **Python 3.12** (یا 3.11) | برنامه Python 3.11+ می‌خواهد؛ `start-panel.sh` هم پایتون محلی می‌سازد |
| Database | **PostgreSQL** | انتخاب پنل اجباری است، ولی برنامه فقط SQLite دارد؛ **به PostgreSQL وصل نمی‌شویم** و داده‌ای داخلش نمی‌رود |
| Name | دلخواه، مثلاً `firward` | فقط برچسب پنل است |

> **دیتابیس برنامه عوض نمی‌شود:** همیشه SQLite در `MPP_DATA_DIR/mpp.db` (پیش‌فرض `data/mpp.db`) است. `start-panel.sh` مسیر `MPP_DB_URL` را روی همین SQLite ثابت می‌کند و متغیرهای DB پنل (مثل `DATABASE_URL`) را نادیده می‌گیرد. `MPP_DB_URL` را در پنل ست نکن.

### گام ۱: فایل‌هایی که آپلود می‌شوند

1. `mpp-panel-bundle.tar.gz` — بستهٔ سبک حدود **۴MB** ساخته‌شده با `scripts/linux/make_server_bundle.py --profile panel` (کد، `requirements.txt` پین‌شده، `deploy/`، تنظیمات direct، دیتابیس سازگار و `.env` ابر). کد دسکتاپ/Studio داخل آن نیست.
2. `mpp-key-escrow.json` — فقط اگر `MPP_MASTER_KEY` را در Variables پنل وارد نمی‌کنی. فایل escrow با `mpp.exe key-export` روی ویندوز ساخته می‌شود. روی Desktop مالک، فایل `mpp-key-escrow-passphrase.txt` گذرواژهٔ همین فایل را دارد؛ آن را فقط در `MPP_ESCROW_PASSPHRASE` پنل (موقت) وارد کن و بعد هر دو فایل را پاک کن.

### گام ۲: آپلود و Extract در تب Files

1. در Wispbyte سرور `firward` را باز کن و به تب **Files** برو.
2. `mpp-panel-bundle.tar.gz` را از Desktop در **Root folder** (پوشهٔ اصلی سرور) آپلود کن.
3. روی فایل tar.gz راست‌کلیک کن (یا منوی سه‌نقطه) و **Extract / Unarchive** را بزن. محتوا داخل پوشهٔ `app/` باز می‌شود.
4. فایل tar.gz را بعد از Extract حذف کن تا ۴MB دیسک آزاد شود.
5. `mpp-key-escrow.json` را از Desktop **داخل پوشهٔ `app/`** آپلود کن (کنار `.env` و `data/`). اگر اشتباهی در Root گذاشتی هم مشکلی نیست؛ اسکریپت هر دو جا را می‌گردد.
6. دوباره به تب **Console** برگرد.

### گام ۳: Start Command و Variables

در پنل به **Configuration → Startup** (یا بخش Startup Command) برو و Start Command را دقیقاً این بگذار:

```bash
bash app/deploy/panel/start-panel.sh
```

(اگر محتوا را مستقیم در Root باز کردی و پوشهٔ `app/` نداری: `bash deploy/panel/start-panel.sh`)

در همان صفحهٔ Startup / Variables این متغیرها را اضافه کن (نام‌ها را دقیقاً همین‌طور بنویس):

| متغیر | مقدار | توضیح |
|---|---|---|
| `MPP_WEB_TOKEN` | یک رشتهٔ تصادفی حداقل ۱۶ نویسه (مثلاً خروجی `openssl rand -hex 24`) | **اجباری**؛ ورود به پنل وب با همین توکن است و هیچ‌وقت در لاگ یا صفحه چاپ نمی‌شود |
| `MPP_WEB_HOST` | `0.0.0.0` | تا پلن از بیرون به پنل برسد؛ پیش‌فرض اسکریپت هم همین است |
| `MPP_ESCROW_PASSPHRASE` | همان گذرواژهٔ داخل `mpp-key-escrow-passphrase.txt` روی Desktop | **موقت**؛ فقط برای یک بار Start تا `mpp-key-escrow.json` به `.env` منتقل شود |
| `MPP_WEB_PORT` | خالی بگذار (یا اگر لازم شد پورت نمایش‌داده‌شده در پنل) | اسکریپت به‌ترتیب `MPP_WEB_PORT`، `PORT`، `SERVER_PORT` و در نهایت `8765` را برمی‌دارد |
| `MPP_DATA_DIR` | خالی (پیش‌فرض `app/data`) یا مثلاً `/home/container/app/data` | مسیر پایدار دیتابیس، رسانه، بکاپ |
| `MPP_HEAVY_WORK` | خالی (یعنی `safe`؛ پیش‌فرض اسکریپت) | حالت امن: سرور خودش کارهای سنگین را با سقف انجام می‌دهد. `0` = خاموش، `1` = بدون سقف امن (بخش «حالت امن» پایین‌تر) |

`MPP_CLOUD_URL`، `MPP_ENGINE_SECRET` و `MPP_CLOUD_ADMIN_TOKEN` از قبل داخل `.env` بسته هستند و لازم نیست دوباره وارد شوند (اگر پنل همان نام‌ها را تعریف کرد، مقدار ویندوز را بگذار). `MPP_MASTER_KEY` را فقط اگر escrow آپلود نکردی وارد کن (۶۴ نویسه hex). `MPP_DB_URL`، `DATABASE_URL` و هر متغیر دیتابیس دیگر را ست نکن.

### حالت امن روی سرور ۵۱۲MB — سرور کار سنگین را با سقف انجام می‌دهد و کامپیوتر کمک می‌کند

`start-panel.sh` به‌طور پیش‌فرض `MPP_HEAVY_WORK=safe` می‌گذارد. در این حالت سرور خودش کارهای سنگین را انجام می‌دهد ولی با سقف امن تا روی ۵۱۲ مگ رم کشته نشود؛ هر کاری از سقف رد شود رد می‌شود (یا دانلود برای کامپیوتر کنار گذاشته می‌شود). `MPP_HEAVY_WORK=0` همهٔ کارهای سنگین را خاموش می‌کند و `MPP_HEAVY_WORK=1` سقف‌ها را برمی‌دارد (حالت کامل ویندوز). روی ویندوز پیش‌فرض `full` است.

| سقف امن (فقط در `safe`) | پیش‌فرض | متغیر پنل | رفتار وقتی رد شود |
|---|---|---|---|
| تعداد کار سنگین هم‌زمان (دانلود/استوری) | ۱ | `MPP_HEAVY_MAX_CONCURRENT` (۱ تا ۴) | دانلود جدید با پیام فارسی روشن رد و برای کامپیوتر صف می‌شود؛ استوری به صف برمی‌گردد (۳۰ ثانیه بعد دوباره تلاش) |
| حجم دانلود | ۱۰ مگابایت | `MPP_HEAVY_MAX_DOWNLOAD_MB` (۱ تا ۵۰) | فایل بزرگ‌تر از سقف دانلود نمی‌شود؛ پیام «از سقف امن سرور بزرگ‌تر است» و صف برای کامپیوتر |
| زمان دانلود | ۴۵ ثانیه | `MPP_HEAVY_DOWNLOAD_TIMEOUT_SECONDS` (۵ تا ۳۰۰) | دانلود قطع و برای کامپیوتر صف می‌شود |
| حجم ورودی استوری/تصویر | ۸ مگابایت | `MPP_HEAVY_MAX_STORY_MB` (۱ تا ۵۰) | استوری به «نیازمند بررسی مدیر» با کد `HEAVY_WORK_LIMIT` می‌رود تا روی کامپیوتر منتشر شود |
| ابعاد تصویر استوری | ۱۶ میلیون پیکسل | `MPP_HEAVY_MAX_STORY_PIXELS` | همان `HEAVY_WORK_LIMIT` |
| زمان پردازش استوری | ۳۰ ثانیه | `MPP_HEAVY_STORY_TIMEOUT_SECONDS` (۵ تا ۳۰۰) | همان `HEAVY_WORK_LIMIT` |

**در `safe` این کارها روی سرور روشن‌اند:** دانلود مستقیم/سایت با سقف بالا (yt-dlp/ffmpeg)، ساخت استوری ۹:۱۶ با سقف، tickهای خودکار گروه/عضویت (با محدودیت‌های موجود)، همگام‌سازی خودکار ابر و بکاپ خودکار (با سقف بکاپ ۲ روزانه + ۱ هفتگی).

**در `MPP_HEAVY_WORK=0` (اختیاری):** همان حالت قبلی — دانلودر، پردازش استوری (`HEAVY_WORK_DISABLED`)، tickهای گروه/عضویت، همگام‌سازی خودکار ابر و بکاپ خودکار خاموش می‌شوند. فوروارد هسته، پنل وب، `/health`، prune و بکاپ دستی همیشه روشن‌اند.

**کامپیوتر به‌عنوان کمک (helper):** وقتی موتور ویندوزی با این دو متغیر در `.env` نصب زنده اجرا شود، خودش به سرور ملحق می‌شود:

```
MPP_PRIMARY_URL=http://78.154.103.30:13182
MPP_HELPER_TOKEN=<همان مقدار MPP_WEB_TOKEN سرور>
```

- حالت helper در کامپیوتر: فوروارد محلی، polling ربات‌ها، زیرربات‌ها و موتور ابری کامپیوتر **کاملاً متوقف** می‌شوند تا هیچ پستی دو بار فوروارد نشود و دو موتور روی یک توکن ربات با هم تداخل نکنند. صف و دیتابیس مرجع فقط روی سرور است.
- کامپیوتر هر چند ثانیه از `POST /api/helper/claim` سرور (با هدر `X-MPP-Token`) یک کار دانلود سنگین می‌گیرد (claim اتمی؛ هر کار فقط یک بار به یک helper داده می‌شود)، فایل را با سقف کامل ویندوز دانلود می‌کند، با همان ربات مدیر به همان چت می‌فرستد و نتیجه را با `POST /api/helper/result` گزارش می‌کند.
- کارهایی که سرور در `safe` رد می‌کند (بزرگ‌تر از ۱۰MB، بزرگ‌تر از سقف زمان، یا وقتی یک کار سنگین دیگر در حال اجراست) در صف `heavy_download_tasks` دیتابیس سرور ثبت می‌شوند و همین کامپیوتر آن‌ها را انجام می‌دهد. اگر کامپیوتر خاموش باشد، کار در صف می‌ماند و بعد از روشن شدن انجام می‌شود.
- اگر کامپیوتر helper بعد از مرگ وسط کار، lease را از دست بدهد (پیش‌فرض ۱۸۰ ثانیه)، کار به صف برمی‌گردد.
- اگر فقط کامپیوتر را روشن کنی و `MPP_PRIMARY_URL` را نگذاری، موتور محلی مثل قبل مستقل کار می‌کند و خطر ارسال دوباره با سرور برمی‌گردد؛ پس یا سرور را Stop کن یا متغیرهای بالا را بگذار.
- استوری بزرگ‌تر از سقف خودکار به کامپیوتر منتقل نمی‌شود؛ در «نیازمند بررسی مدیر» با کد `HEAVY_WORK_LIMIT` می‌ماند تا از پنل/کامپیوتر منتشر شود.

**همیشه روشن (سبک و هستهٔ کار):** دریافت پست کانال، صف و ارسال/فوروارد (شامل پیوست‌های رسانه‌ای)، پنل وب و `/health`، endpointهای helper (فقط با توکن)، پاک‌سازی فایل موقت/دانلود قدیمی، prune محدود دیتابیس و بکاپ دستی. حالت و سقف‌ها در `mpp doctor` زیر `heavy_work` و نقش در `/health` زیر `coordination` دیده می‌شوند.

### گام ۴: Start و آدرس/پورت عمومی

1. در بالای صفحهٔ سرور دکمهٔ **Start** را بزن.
2. برای اولین بار نصب وابستگی‌های پین‌شده داخل `.venv` یک تا دو دقیقه طول می‌کشد؛ در Console خط‌های `[start-panel] installing pinned runtime dependencies`، بعد `starting MPP`، سپس `health: ...` و `running...` را ببین.
3. آدرس عمومی از کادر **ADDRESS** سمت راست صفحهٔ سرور می‌آید؛ مثلاً `78.154.103.30:13182`. همان `IP:PORT` آدرس پنل وب و `/health` است:
   - سلامت: `http://78.154.103.30:13182/health`
   - پنل: `http://78.154.103.30:13182/` (صفحهٔ ورود؛ توکن `MPP_WEB_TOKEN` را وارد کن)
   اگر آدرس دیگری در کادر ADDRESS دیدی، همان را با `/health` باز کن. اگر `/health` جواب نداد، `MPP_WEB_PORT` را در Variables دقیقاً برابر شمارهٔ پورت همان ADDRESS بگذار و دوباره Start کن.
4. بعد از اولین Start موفق، `MPP_ESCROW_PASSPHRASE` را از Variables **حذف کن** و `mpp-key-escrow.json` را از Files پاک کن. کلید در `.env` داخل `app/` ذخیره شده و دیگر لازم نیست.

این اسکریپت در هر Start: Python/venv و وابستگی‌های پین‌شده را آماده می‌کند، `settings.toml` را direct می‌کند، `mpp serve --confirm-live` را اجرا می‌کند (موتور ربات + پنل وب + `/health` در یک پروسه) و اگر پروسه کرش کند یا با سقف حافظه کشته شود (کد ۱۳۷) با backoff ۵ تا ۶۰ ثانیه دوباره بالا می‌آورد.

> اگر دیتابیس **خالی و تازه** باشد، فوروارد واقعی تا تأیید مالک متوقف است (پیام `publication is paused until the manager approves the first real run`). در آن حالت در پنل مدیریت دکمهٔ Arm را بزن یا در کنسول `MPP_ROOT=/app .venv/bin/python -m mpp arm` را اجرا کن. بستهٔ انتقالی دیتابیس زندهٔ ویندوز از قبل armed است و این مرحله لازم ندارد.

### گام ۵: بررسی سالم بودن و عیب‌یابی

- `http://<IP:PORT>/health` نیازی به توکن ندارد و باید `200` با `"ok": true` و `"status": "ok"` بدهد. فقط نسخه، وضعیت DB و heartbeat را برمی‌گرداند؛ هیچ توکن، مسیر یا شناسهٔ گروهی در آن نیست.
- اگر `503` بود، فیلد `status` را بخوان:
  - `database_unavailable`: دیتابیس باز نشد یا خراب است؛ فضای دیسک و پوشهٔ `app/data` را ببین.
  - `engine_heartbeat_stale` یا `engine_stalled`: موتور هنوز heartbeat تازه ننوشته؛ چند ثانیه صبر کن یا خطاهای Console را ببین.
  - `global_stop`: توقف اضطراری در پنل فعال است.
- در Console خط‌های `health: http://.../health`، `dashboard: http://.../`، `hybrid engine started` و `cloud sync ok` را ببین. لاگ کامل: `app/logs/mpp.log` (حداکثر ۲MB فایل جاری + ۲ فایل چرخشی).
- فایل `app/data/engine-alive.json` باید `"stalled": false` و `updated_at` تازه داشته باشد.
- پنل مدیریت را باز کن؛ صفحهٔ ورود می‌آید. اگر بدون توکن `/api/console` را صدا بزنی باید `403` بدهد و `/` صفحهٔ ورود (`401`).
- در تلگرام از حساب مالک به `@alinaziribot` دستور `/help` بفرست.

### مصرف منابع و محدودیت‌های ۵۱۲MB / ۱GB (اندازه‌گیری واقعی)

در تست کانتینر لینوکسی با محدودیت دقیق `--memory=512m --cpus=0.35`:

- کل کانتینر (bash + پایتون + پنل وب) در حالت بی‌کار حدود **۱۰۰ تا ۱۰۸MiB** از ۵۱۲MB رم مصرف کرد؛ خود پایتون حدود **۸۴MiB RSS**. CPU بی‌کار حدود **۰٫۲٪**.
- یک چرخهٔ کامل تستی (ورود به صف + ارسال با آداپتور mock) حافظه را حدود **۲MB** بالا برد (۸۲٫۷ → ۸۴٫۳MiB) و تحویل `published` شد.
- کل `/app` بعد از نصب وابستگی‌ها حدود **۹۵MB** بود (بستهٔ استخراج‌شده ۱۴MB + venv). روی دیسک ۱GB جا برای دیتابیس ۸MB و بکاپ‌ها می‌ماند.
- سقف‌هایی که اسکریپت اعمال می‌کند: حداکثر **۶ worker** برای پنل وب (درخواست اضافه `503` می‌گیرد)، SQLite با استخر حداکثر ۱۰ اتصال و کش ۲MB برای هر اتصال، `MALLOC_ARENA_MAX=2`، بدون bytecode (`PYTHONDONTWRITEBYTECODE=1`)، بدون core dump (`ulimit -c 0`)، و `MPP_HEAVY_WORK=safe` برای سقف امن کارهای سنگین (پیش‌فرض).
- لاگ‌ها: `mpp.log` با سقف ۲MB و ۲ بکاپ (حداکثر ~۶MB) و فایل‌های چرخشی اضافی در هر Start پاک می‌شوند. بکاپ‌ها: ۲ بکاپ روزانه + ۱ هفتگی (حداکثر ۳ فایل `.enc`). فایل‌های موقت قدیمی‌تر از ۱ ساعت و دانلودهای قدیمی‌تر از ۱۲ ساعت خودکار پاک می‌شوند.
- اگر پنل پروسه را به‌خاطر رم بکشد (کد ۱۳۷)، اسکریپت آن را تشخیص می‌دهد و با backoff دوباره اجرا می‌کند.

### بکاپ روی پنل

- بکاپ خودکار/دستی برنامه در `app/data/backups/` (یا `MPP_DATA_DIR/backups/`) ساخته می‌شود. فقط ۳ بکاپ آخر نگه داشته می‌شود؛ فایل‌های `*.enc` را دوره‌ای از File Manager دانلود کن.
- قبل از هر آپدیت، کل پوشهٔ `data/` (دیتابیس + `media` + `branding` + `engine-id.txt`) و `.env` را دانلود کن. بدون `MPP_MASTER_KEY` یا escrow، توکن‌های رمزنگاری‌شدهٔ داخل دیتابیس خوانده نمی‌شوند.
- روی VPS با systemd، بکاپ روزانه در `/var/backups/mpp` ساخته می‌شود (بخش ۶).

### نکتهٔ امنیتی پنل وب

`/` اول صفحهٔ ورود نشان می‌دهد و کوکی فقط بعد از توکن درست ست می‌شود. `start-panel.sh` روی آدرس غیرلوکال بدون توکن بالا نمی‌آید. توکن را در چت، اسکرین‌شات یا لاگ نفرست.

> ⚠️ **خطر ارسال دوباره:** تا وقتی موتور ویندوزی بدون حالت helper روشن است، سرور را با همان دیتابیس زنده Start نکن. اول موتور ویندوزی، `MPP-Autostart` و `MPP-Watchdog` را خاموش کن؛ بعد Start بزن. اگر موتور ویندوزی را با `MPP_PRIMARY_URL` و `MPP_HELPER_TOKEN` به حالت helper ببری، خودش فوروارد و polling را متوقف می‌کند و می‌تواند کنار سرور روشن بماند. اگر خواستی موتور محلی مستقل کار کند، اول سرور را Stop کن.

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
