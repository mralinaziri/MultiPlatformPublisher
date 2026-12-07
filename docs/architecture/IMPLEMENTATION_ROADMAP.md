# IMPLEMENTATION_ROADMAP — میسیون‌های اجرایی

هر میسیون کوچک، مستقل و قابل‌تست است. هیچ میسیونی بیش از یک نگرانی اصلی ندارد.
**اجرای هیچ‌کدام بدون تأیید مالک آغاز نمی‌شود.**

---

## M03 — تثبیت درخت کاری و CI

- **دامنه:** commit اصلاح تست‌های SOCKS + CHANGELOG؛ افزودن job ابری به CI.
- **فایل:** `tests/test_ai_proxy.py`, `tests/test_tunnel_proxy.py`,
  `docs/project-memory/CHANGELOG.md`, `.github/workflows/ci.yml`.
- **وابستگی:** هیچ.
- **خروجی:** `git status` پاک؛ CI شامل `node --test`.
- **پذیرش:** ۹۱۵ تست سبز؛ ruff سبز؛ cloud tests سبز.
- **تست:** همان سه تست + کل مجموعه.
- **بازگشت:** `git revert`.

## M04 — شکستن `App` (بدون تغییر رفتار)

- **دامنه:** `bootstrap/container.py` + `bootstrap/loops.py`؛ `App` facade.
- **فایل:** `mpp/app.py`, `mpp/bootstrap/*`.
- **وابستگی:** M03.
- **پذیرش:** `test_app_e2e`, `test_desktop_ui`, `test_control_panel` سبز؛
  هیچ فایل > ۱۵۰۰ خط در این مرحله.
- **بازگشت:** shim کامل `App` (import سازگار).

## M05 — قرارداد واحد آداپتور

- **دامنه:** یکی از `protocol.py`/`base.py`/`contract.py` مرجع؛ حذف تدریجی بقیه.
- **فایل:** `mpp/platforms/*`, `mpp/adapters/telegram/protocol.py`.
- **پذیرش:** همهٔ آداپتورها `capabilities` اعلام کنند؛ تست‌های آداپتور سبز.

## M06 — پروتکل Worker v2

- **دامنه:** `/engine/lease`, `attempt_key`, capability filter, account lease.
- **فایل:** `cloud/src/engine.js`, `mpp/hybrid/*`, `cloud/test/worker.test.mjs`.
- **پذیرش:** claim اتمیک؛ result تکراری بی‌اثر؛ تست هم‌زمانی.
- **بازگشت:** نگه‌داشتن مسیر v1.

## M07 — کنترل‌پلین D1 (مشتری/پلن/اعتبار)

- **دامنه:** schema + dual-read/write + backfill + flag.
- **فایل:** `cloud/migrations/*`, `cloud/src/domain/*`, `mpp/cloud/sync.py`.
- **پذیرش:** اختلاف شمارش صفر؛ rollback با فلگ.

## M08 — همکاری batch=5

- **دامنه:** tashkil batch، ایندکس جزئی، تأیید هر ربات، صفحهٔ مالک.
- **فایل:** `mpp/cooperation/*`, migrations, UI.
- **پذیرش:** تست هم‌زمانی ۱۰ همکار؛ ربات غایب → completed نشود.

## M09 — وب‌هوک امن

- **دامنه:** secret token، dedupe update، پاسخ سریع.
- **فایل:** `cloud/src/routes/webhook.js`, `cloud/src/lib/telegram.js`.
- **پذیرش:** هدر غلط 401؛ update تکراری بی‌اثر؛ تست خاموشی.

## M10 — کنسول وب واحد (MVP)

- **دامنه:** ۵ صفحهٔ پرمصرف، RTL، احراز هویت محلی.
- **فایل:** `mpp/ui/web/*`.
- **پذیرش:** بدون خطای کنسول؛ هر داده از سرویس واقعی.

## M11 — سخت‌سازی امنیت

- **دامنه:** rotation، SQLCipher/BitLocker، بکاپ offsite، فعال‌سازی Secret Scanning.
- **پذیرش:** بازیابی روی ماشین تمیز؛ کلید قدیمی باطل.

## M12 — پایش و هشدار

- **دامنه:** uptime، backlog، error rate، اعلان مالک.
- **پذیرش:** هشدار تستی دریافت شود؛ SLO ثبت شود.

## M13 — Worker دوم اختیاری (VPS)

- **دامنه:** capability، affinity، account lease سراسری.
- **پذیرش:** تحویل با PC خاموش (اگر مالک بخواهد)؛ هزینه مستند.

## M14 — پاک‌سازی و مستندسازی

- **دامنه:** حذف Studio/control_panel، ادغام صفحه‌ها، SSOT مستندات.
- **پذیرش:** یک UI؛ یک سند معماری؛ تست سبز.

## ترتیب و گیت

```text
M03 → M04 → (M05 ∥ M06) → M07 → M08 → M09 → M10 → M11 → M12 → (M13) → M14
```

هر میسیون فقط با: تست سبز + مستند به‌روز + بازگشت مستند، بسته می‌شود.

## تخمین نسبی (بدون تعهد زمانی)

| میسیون | اندازه |
|---|---|
| M03 | XS |
| M04 | L |
| M05 | M |
| M06 | M |
| M07 | L |
| M08 | M |
| M09 | S |
| M10 | L |
| M11 | M |
| M12 | S |
| M13 | M |
| M14 | M |
