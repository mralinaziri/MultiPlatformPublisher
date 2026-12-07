# DESKTOP_UI_AUDIT — ممیزی رابط‌های کاربری

**رابط‌های موجود:** سه رابط گرافیکی مستقل + CLI + دو کنسول وب.
هیچ رابطی در این میسیون اجرا/کلیک نشد (فقط بازرسی کد و تست‌های آفلاین).

---

## ۱. پنل دسکتاپ Tk (رابط اصلی)

**فایل:** `mpp/admin/desktop.py` — **۶۵۵۲ خط** · **۲۵ آیتم ناوبری** (`NAV_ITEMS`)

| # | کلید | برچسب | صفحه (کلاس) | وضعیت کد |
|---|---|---|---|---|
| ۱ | dashboard | داشبورد | `DashboardPage` | کامل |
| ۲ | infra | زیرساخت ۲۴/۷ | `InfrastructurePage` | کامل |
| ۳ | subbots | ربات‌ساز زیرمجموعه | `SubBotsPage` | کامل |
| ۴ | onboarding | جذب مشترک | `OnboardingPage` | کامل |
| ۵ | customization | شخصی‌سازی | `CustomizationPage` | کامل |
| ۶ | bots | ربات‌ها | `BotsPage` | کامل |
| ۷ | api_sessions | API و سشن‌ها | `SessionsPage` | کامل |
| ۸ | tunnels | تونل‌ها | `TunnelsPage` | کامل |
| ۹ | customers | مشتریان و پلن‌ها | `CustomersPage` | کامل |
| ۱۰ | quota | گروه و سهمیه | `QuotaPage` | کامل |
| ۱۱ | chains | زنجیرهٔ تکرار | `ChainsPage` | کامل |
| ۱۲ | routes | مسیرهای انتشار | `PublishRoutesPage` | کامل |
| ۱۳ | moderation | مودریشن | `ModerationPage` | کامل |
| ۱۴ | helpers | همکاران و ممیزی | `HelpersPage` | کامل |
| ۱۵ | cooperation | لیست همکاری | `CooperationPage` | کامل |
| ۱۶ | cooperation_center | همکاری با ما | `CooperationCenterPage` | کامل |
| ۱۷ | account_groups | گروه‌های اکانت من | `AccountGroupsPage` | کامل |
| ۱۸ | groups | گروه‌های مقصد | `GroupsPage` | کامل |
| ۱۹ | errors | خطاها | `ErrorsPage` | کامل |
| ۲۰ | review | بررسی مدیر | `ReviewPage` | کامل |
| ۲۱ | unknown | نتایج نامشخص | `UnknownPage` | کامل |
| ۲۲ | emergency | کنترل اضطراری | `EmergencyPage` | کامل |
| ۲۳ | audit | دفتر ممیزی | `AuditPage` | کامل |
| ۲۴ | diagnostics | تشخیص و امنیت | `DiagnosticsPage` | کامل |
| — | — | (پایه) | `LivePage`, `Page` | زیرساخت |

**الگوی تازه‌سازی:** `LivePage` یک حلقهٔ snapshot دارد؛ `App` را از thread جدا
می‌خواند و DB مشترک را با `busy_timeout` تحمل می‌کند.

## ۲. MPP Studio (PySide6)

**فایل:** `mpp/studio/pages.py` (۱۳۴۴ خط) — ۸ صفحه:
`OverviewPage`, `SubBotsPage`, `AiPage`, `HealerChatPage`, `NetworkPage`,
`CustomersPage`, `LogsPage`, `SettingsPage`.

**ارزیابی:** Studio پوشش **کمتر** از Tk دارد (بدون routes/cooperation/errors/
review/unknown/audit/infra/onboarding). نگهداری دو UI موازی، هزینهٔ بالایی دارد و
در تاریخچه یک‌بار حذف و بازگردانده شده است (K-046).

## ۳. کنسول‌های وب

| کنسول | فایل | خطوط | نقش |
|---|---|---|---|
| Dashboard | `mpp/dashboard.py` | ۱۸۰۷ | HTML تک‌صفحه + APIهای JSON، کوکی HttpOnly، `127.0.0.1:8765` |
| UI assets | `mpp/dashboard_ui.py` | ۲۲۶۳ | HTML/CSS/JS همان داشبورد |

**ارزیابی:** تنها رابط با احراز هویت کوکی و same-origin؛ برای پایش خوب است،
اما با Tk هم‌پوشانی کارکردی دارد.

## ۴. CLI

`mpp/cli.py` — **۳۷۱۸ خط**، فرمان‌های مالک/عملیات/تشخیص (`mpp --help`).
پوشش کامل‌تر از هر UI گرافیکی؛ اما نگهداری آن به‌تنهایی سخت است.

## ۵. هم‌پوشانی و دوگانگی (مهم)

| هم‌پوشانی | اثر |
|---|---|
| `helpers` ↔ `cooperation` ↔ `cooperation_center` | سه صفحه برای یک دامنه؛ کاربر نمی‌داند کدام مرجع است |
| `quota` ↔ `groups` ↔ `customers` | نمایش سقف/سهمیه در سه صفحه با محاسبهٔ مستقل |
| `bots` ↔ `subbots` ↔ `api_sessions` | مدیریت ربات/توکن در سه صفحه |
| `customization` ↔ Hub (`mpp/hub/ui.py`) | برند و محتوا در دو رابط |
| Tk ↔ Studio ↔ Web | چهار پیاده‌سازی از یک داشبورد |

این‌ها «صفحهٔ تکراری» به معنای باگ نیستند، اما **بار شناختی و ریسک واگرایی**
ایجاد می‌کنند (مثلاً یک قاعده در یک صفحه اعمال شود و در دیگری نه).

## ۶. باگ‌ها/شکاف‌های شناسایی‌شده

| # | موضوع | شاهد | وضعیت |
|---|---|---|---|
| U-1 | نبود صفحهٔ «لاگ زنده» در NAV دسکتاپ (فقط تشخیص و CLI) | `NAV_ITEMS` | Missing |
| U-2 | نبود صفحهٔ «ویرایش/حذف پست منتشرشده» | هیچ‌جا | Missing |
| U-3 | نبود نمایش «چرا این تحویل بلوکه شد» به‌صورت یکپارچه در همهٔ صفحه‌ها | دلایل در `gate.py` هست، UIها جدا نمایش می‌دهند | Partially |
| U-4 | دکمه‌های پنل در محیط واقعی کلیک نشده‌اند؛ فقط تست‌های آفلاین | `tests/test_desktop_ui.py`, `test_all_34_features.py` | Unknown (واقعی) |
| U-5 | Studio و Tk می‌توانند هم‌زمان اجرا شوند (دو فرایند، یک DB) | `single_instance.py` فقط برای یک نمونه | ریسک |
| U-6 | صفحهٔ «همکاری با ما» تازه است و بازبینی چشمی نشده | `CooperationCenterPage` | Unknown |

## ۷. جمع‌بندی

- **قوی:** پوشش دامنه در Tk بسیار کامل است؛ هر زیرسیستم یک صفحه دارد.
- **ضعیف:** چهار UI موازی، فایل‌های غول و هم‌پوشانی صفحه‌ها.
- **توصیه:** Tk به‌عنوان مرجع عملیات بماند؛ Studio و داشبورد وب به‌تدریج در یک
  رابط وب واحد ادغام شوند (نگاه کنید به `REBUILD_RECOMMENDATIONS.md`).
