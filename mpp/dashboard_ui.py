"""The rebuilt 18-panel operations console (single-page, dark, RTL).

Security contract for this module:

* The page contains **no data**: every value is fetched from ``/api/console``
  and rendered through ``esc()`` / ``attr()``, so a stored payload can never
  become markup or script.
* No secret is rendered anywhere; the API only returns masked markers.
* Every write uses ``fetch`` with the same-origin HttpOnly cookie and is
  confirmed when destructive; a failure is shown as a toast and never reloads
  the page.
"""

HTML = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<link rel="icon" type="image/x-icon" href="/favicon.ico">
<link rel="apple-touch-icon" href="/assets/app.png">
<title>MPP v3 — مرکز عملیات فوروارد تلگرام</title>
<style>
:root{
  --bg:#F8FAFC;--bg2:#FFFFFF;--surface:#FFFFFF;--surface-elev:#F1F5F9;
  --line:#E2E8F0;--line-soft:#F1F5F9;
  --text:#0F172A;--muted:#475569;
  --accent:#2563EB;--accent-strong:#1D4ED8;--accent-soft:#DBEAFE;--accent-deep:#1E3A8A;
  --accent2:#0284C7;--accent2-soft:#E0F2FE;
  --ok:#047857;--ok-bg:#D1FAE5;--ok-text:#064E3B;
  --warn:#B45309;--warn-bg:#FEF3C7;--warn-text:#78350F;
  --bad:#DC2626;--bad-bg:#FEE2E2;--bad-text:#7F1D1D;
  --sidebar:#0F172A;--sidebar-elev:#1E293B;--on-sidebar:#F8FAFC;--on-sidebar-var:#E2E8F0;
  --radius:12px;--radius-sm:8px;--radius-lg:16px;
  --shadow:0 1px 2px rgba(15,23,42,.05),0 4px 16px rgba(15,23,42,.06);
  --mono:"JetBrains Mono","Cascadia Mono",Consolas,monospace;
  --ui:Vazirmatn,"Segoe UI",Tahoma,sans-serif;
}
*{box-sizing:border-box}
html,body{height:100%}
body{
  margin:0;color:var(--text);background:var(--bg);
  font-family:var(--ui);font-size:13px;line-height:20px;
  font-feature-settings:"ss01";-webkit-font-smoothing:antialiased;
}
button,input,select,textarea{font-family:inherit;font-size:12px;color:inherit}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
b,strong{font-weight:700}
.mono,code,kbd{font-family:var(--mono);direction:ltr;unicode-bidi:embed}
::-webkit-scrollbar{width:9px;height:9px}
::-webkit-scrollbar-track{background:var(--surface-elev)}
::-webkit-scrollbar-thumb{background:#CBD5E1;border-radius:9px;border:2px solid var(--surface-elev)}
::-webkit-scrollbar-thumb:hover{background:#94A3B8}

/* ------------------------------------------------------------ window chrome */
.titlebar{
  display:flex;align-items:center;justify-content:space-between;gap:12px;
  height:36px;flex:0 0 36px;padding:0 12px;background:var(--sidebar);
  border-bottom:1px solid var(--sidebar-elev);color:var(--on-sidebar);
  user-select:none;font-size:11.5px;
}
.titlebar .tb-left,.titlebar .tb-right{display:flex;align-items:center;gap:8px;min-width:0}
.titlebar .mark{
  width:20px;height:20px;border-radius:6px;background:var(--accent);flex:0 0 20px;
  display:flex;align-items:center;justify-content:center;
}
.titlebar .mark svg{display:block}
.titlebar b{font-size:12px;font-weight:700}
.titlebar .ver{font-family:var(--mono);font-size:10.5px;color:var(--on-sidebar-var)}
.titlebar .note{color:var(--on-sidebar-var);font-size:10.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.titlebar .sep{color:#64748B}

.app{display:flex;height:calc(100vh - 36px);overflow:hidden;background:var(--bg)}

/* ------------------------------------------------------------------ sidebar */
.sidebar{
  width:248px;flex:0 0 248px;display:flex;flex-direction:column;gap:10px;
  padding:0 0 10px;background:var(--sidebar);color:var(--on-sidebar);
  overflow:auto;border-inline-start:0;
}
.brand{display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid var(--sidebar-elev)}
.brand img{width:34px;height:34px;border-radius:9px;background:var(--accent);padding:3px}
.brand b{display:block;font-size:14px;color:var(--on-sidebar)}
.brand span{display:block;font-size:10.5px;color:var(--on-sidebar-var)}
.nav{display:flex;flex-direction:column;gap:2px;padding:8px}
.nav .grp{
  display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;
  padding:8px 10px;border:1px solid #334155;border-radius:9px;background:transparent;
  color:var(--on-sidebar-var);font-size:12.5px;font-weight:600;text-align:right;cursor:pointer;
  margin-bottom:3px;
  transition:background 120ms ease-out,color 120ms ease-out,border-color 120ms ease-out;
}
.nav .grp:hover{background:var(--sidebar-elev);color:var(--on-sidebar);border-color:#475569}
.nav .grp.active{background:var(--accent);border-color:var(--accent);color:#fff}
.nav .grp .n{font-family:var(--mono);font-size:10px;color:inherit;opacity:.8}
.nav .sub{display:none;flex-direction:column;gap:1px;margin:2px 6px 6px;padding-inline-start:8px;border-inline-start:1px solid var(--sidebar-elev)}
.nav .sub.open{display:flex}
.nav .sub button{
  display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;
  padding:6px 9px;border:1px solid transparent;border-radius:7px;background:transparent;
  color:#B8C5D6;font-size:11.5px;text-align:right;cursor:pointer;
  transition:background 120ms ease-out,color 120ms ease-out;
}
.nav .sub button:hover{background:var(--sidebar-elev);color:var(--on-sidebar)}
.nav .sub button.active{background:rgba(37,99,235,.22);border-color:rgba(37,99,235,.55);color:#fff;font-weight:700}
.nav .sub button .badge-n{
  font-family:var(--mono);font-size:9.5px;padding:1px 5px;border-radius:999px;
  background:var(--bad);color:#fff;font-variant-numeric:tabular-nums;
}
.nav .sub button.active .badge-n{background:#fff;color:var(--accent-strong)}
.sidefoot{
  margin-top:auto;border-top:1px solid var(--sidebar-elev);padding:10px 12px;
  font-size:10.5px;color:#94A3B8;display:grid;gap:4px;
}
.sidefoot b{color:var(--on-sidebar-var);font-family:var(--mono);font-size:10.5px}
.sidefoot .who{display:flex;align-items:center;justify-content:space-between;padding-bottom:6px;border-bottom:1px solid var(--sidebar-elev)}
.sidefoot .who span{color:var(--on-sidebar);font-size:11.5px}

/* --------------------------------------------------------------- workspace */
.workspace{flex:1;min-width:0;display:flex;flex-direction:column;background:var(--bg)}
.topbar{
  display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;
  padding:9px 20px;border-bottom:1px solid var(--line);background:var(--surface);flex:0 0 auto;
}
.topbar h1{margin:0;font-size:17px;line-height:26px;font-weight:700;letter-spacing:-.2px}
.topbar .sub{display:block;font-size:11px;color:var(--muted);margin-top:1px}
.topbar .stamp{display:block;font-size:10.5px;color:#64748B;margin-top:1px}
.page-id{min-width:180px}
.tb-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.search{
  display:flex;align-items:center;gap:7px;min-width:230px;flex:1 1 240px;max-width:420px;
  background:var(--bg);border:1px solid var(--line);border-radius:var(--radius-sm);padding:5px 10px;
}
.search:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px rgba(37,99,235,.12)}
.search input[type=search]{border:0;background:transparent;padding:2px 0;flex:1;min-width:80px;outline:0;color:var(--text)}
.search input[type=search]::placeholder{color:#94A3B8}
.search .key{
  font-family:var(--mono);font-size:9.5px;color:#64748B;background:var(--surface-elev);
  border:1px solid var(--line);border-radius:5px;padding:1px 5px;direction:ltr;
}
.chip{
  display:inline-flex;align-items:center;gap:6px;padding:4px 9px;border-radius:999px;
  border:1px solid var(--line);background:var(--surface-elev);font-size:10.5px;
  color:var(--muted);font-family:var(--mono);white-space:nowrap;
}
.chip.ok{background:var(--ok-bg);border-color:#A7F3D0;color:var(--ok-text)}
.chip.bad{background:var(--bad-bg);border-color:#FECACA;color:var(--bad-text)}
.chip.warn{background:var(--warn-bg);border-color:#FDE68A;color:var(--warn-text)}
.dot{width:7px;height:7px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 3px rgba(4,120,87,.16)}
.dot.bad{background:var(--bad);box-shadow:0 0 0 3px rgba(220,38,38,.16)}

/* ------------------------------------------------------------------ buttons */
.btn{
  display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);
  background:var(--surface);border-radius:var(--radius-sm);padding:6px 11px;cursor:pointer;
  font-size:11.5px;color:var(--text);transition:background 120ms ease-out,border-color 120ms ease-out;
}
.btn:hover{background:var(--surface-elev);border-color:#CBD5E1}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
.btn.primary:hover{background:var(--accent-strong);border-color:var(--accent-strong)}
.btn.danger{background:var(--bad-bg);border-color:#FCA5A5;color:var(--bad-text);font-weight:600}
.btn.danger:hover{background:var(--bad);border-color:var(--bad);color:#fff}
.btn.sm{padding:3px 8px;font-size:10.5px;border-radius:6px}
.btn:disabled{opacity:.55;cursor:progress}

/* ----------------------------------------------------------------- content */
main{flex:1;overflow:auto;padding:18px 20px 28px}
.pane{display:none;flex-direction:column;gap:14px;max-width:1600px}
.pane.active{display:flex}
.pane-head{display:flex;align-items:flex-end;justify-content:space-between;gap:10px;flex-wrap:wrap}
.pane-head h2{margin:0;font-size:15px;font-weight:700}
.pane-head p{margin:3px 0 0;color:var(--muted);font-size:11.5px;max-width:860px;line-height:1.8}
.grid{display:grid;gap:10px}
.kpis{grid-template-columns:repeat(auto-fit,minmax(158px,1fr))}
.kpi{
  border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);
  padding:11px 12px;box-shadow:var(--shadow);min-width:0;
}
.kpi span{font-size:11px;color:var(--muted)}
.kpi b{display:block;font-size:22px;line-height:30px;margin-top:4px;font-family:var(--mono);font-weight:700;color:var(--text);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.kpi.ok b{color:var(--ok)}
.kpi.warn b{color:var(--warn)}
.kpi.bad b{color:var(--bad)}
.kpi.purple b{color:var(--accent2)}
.panel{
  border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);
  overflow:hidden;box-shadow:var(--shadow);
}
details.panel>summary.head{cursor:pointer;list-style:none}
details.panel>summary.head::-webkit-details-marker{display:none}
details.panel>summary.head::after{content:"▾";color:var(--muted);font-size:11px}
details.panel[open]>summary.head::after{content:"▴"}
.panel .head{
  display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 13px;
  border-bottom:1px solid var(--line-soft);background:var(--surface-elev);flex-wrap:wrap;
}
.panel .head b{font-size:12px;font-weight:700}
.panel .body{padding:13px}
.toolbar{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:8px 11px;border-bottom:1px solid var(--line-soft);background:var(--surface)}
.toolbar input[type=search]{
  flex:1;min-width:180px;border:1px solid var(--line);border-radius:var(--radius-sm);
  background:var(--bg);padding:6px 9px;color:var(--text);
}
.table-wrap{overflow:auto;max-height:500px}
table{width:100%;border-collapse:collapse;font-size:11.5px}
th,td{padding:8px 10px;text-align:right;border-bottom:1px solid var(--line-soft);vertical-align:middle}
thead th{
  position:sticky;top:0;background:var(--surface-elev);color:var(--muted);
  font-size:10.5px;z-index:2;font-weight:600;white-space:nowrap;
  border-bottom:1px solid var(--line);
}
tbody tr{transition:background 120ms ease-out}
tbody tr:hover{background:#F8FAFC}
tbody tr.row-active{background:var(--accent-soft)}
td .sub{display:block;font-family:var(--mono);font-size:9.5px;color:#64748B;direction:ltr;margin-top:2px}
td .sub-fa{direction:rtl;font-family:var(--ui)}
td .sub.ok{color:var(--ok)}
td .sub.bad{color:var(--bad)}
.badge{
  display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:999px;
  font-size:10.5px;border:1px solid transparent;white-space:nowrap;font-weight:500;
}
.badge.ok{background:var(--ok-bg);color:var(--ok-text);border-color:#A7F3D0}
.badge.warn{background:var(--warn-bg);color:var(--warn-text);border-color:#FDE68A}
.badge.bad{background:var(--bad-bg);color:var(--bad-text);border-color:#FECACA}
.badge.purple,.badge.info{background:var(--accent2-soft);color:var(--on-secondary-container,#075985);border-color:#BAE6FD}
.badge.muted{background:var(--surface-elev);color:var(--muted);border-color:var(--line)}
.actions{display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end}
.empty{padding:20px;text-align:center;color:var(--muted);font-size:11.5px}

/* -------------------------------------------------------------------- forms */
.form{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:9px;align-items:end}
.field{display:flex;flex-direction:column;gap:4px}
.field label{font-size:10.5px;color:var(--muted);font-weight:500}
input[type=text],input[type=password],input[type=number],input[type=email],select,textarea{
  border:1px solid var(--line);border-radius:var(--radius-sm);background:var(--surface);
  padding:7px 9px;color:var(--text);width:100%;
  transition:border-color 120ms ease-out,box-shadow 120ms ease-out;
}
input[type=text]:focus,input[type=password]:focus,input[type=number]:focus,
select:focus,textarea:focus{
  outline:0;border-color:var(--accent);box-shadow:0 0 0 3px rgba(37,99,235,.12);
}
input[type=checkbox]{width:auto;accent-color:var(--accent)}
.checklist{
  display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:5px;max-height:250px;
  overflow:auto;border:1px solid var(--line);border-radius:var(--radius-sm);padding:8px;background:var(--bg);
}
.checklist label{display:flex;gap:6px;align-items:center;font-size:11px;background:var(--surface);border:1px solid var(--line-soft);border-radius:6px;padding:4px 7px}
.note{font-size:10.5px;color:var(--muted);line-height:1.8}
.hint{font-size:10.5px;color:var(--muted);margin-top:6px;line-height:1.8}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}
.kv div{background:var(--bg);border:1px solid var(--line);border-radius:var(--radius-sm);padding:8px;min-width:0;overflow-wrap:anywhere}
.kv span{display:block;font-size:10px;color:var(--muted)}
.kv b{font-family:var(--mono);font-size:12px;word-break:break-word;color:var(--text)}
.stream{
  display:flex;flex-direction:column;gap:3px;max-height:280px;overflow:auto;
  font-family:var(--mono);font-size:10.5px;direction:ltr;
}
.stream div{flex:0 0 auto;padding:4px 7px;border-radius:6px;background:var(--bg);border:1px solid var(--line-soft);color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stream div.ok{color:var(--ok-text);background:var(--ok-bg);border-color:#A7F3D0}
.stream div.bad{color:var(--bad-text);background:var(--bad-bg);border-color:#FECACA}
.stream div.warn{color:var(--warn-text);background:var(--warn-bg);border-color:#FDE68A}
.banner{width:100%;height:84px;object-fit:cover;border-radius:var(--radius);border:1px solid var(--line);opacity:.92}
.hico{width:16px;height:16px;border-radius:4px;vertical-align:-3px;margin-inline-end:5px}
.bico{width:13px;height:13px;border-radius:3px}
.topbar img{width:13px;height:13px;vertical-align:-2px;margin-inline-end:4px}
.split{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:12px;align-items:start}

/* ------------------------------------------------------------------- toasts */
.toasts{
  position:fixed;inset-inline-start:18px;bottom:18px;z-index:90;display:flex;
  flex-direction:column;gap:7px;max-width:min(430px,90vw);
}
.toast{
  border-radius:var(--radius-sm);padding:9px 12px;font-size:11.5px;border:1px solid var(--line);
  background:var(--surface);box-shadow:0 10px 30px rgba(15,23,42,.14);
  animation:in .18s ease-out;
}
.toast.ok{border-color:#A7F3D0;background:var(--ok-bg);color:var(--ok-text)}
.toast.bad{border-color:#FECACA;background:var(--bad-bg);color:var(--bad-text)}
.toast.warn{border-color:#FDE68A;background:var(--warn-bg);color:var(--warn-text)}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}

@media (max-width:1000px){.split{grid-template-columns:1fr}}
@media (max-width:820px){
  .app{flex-direction:column;height:auto;min-height:calc(100vh - 36px)}
  .sidebar{width:100%;flex:0 0 auto;max-height:230px;overflow:auto}
  .nav .sub.open{display:flex}
  .sidefoot{display:none}
  .titlebar .note{display:none}
  main{padding:12px}
  .topbar{padding:8px 12px;gap:8px}
  .search{max-width:none;order:3;flex-basis:100%}
}
</style>
</head>
<body>
<div class="titlebar">
  <div class="tb-left">
    <span class="mark" aria-hidden="true">
      <svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M2 8L14 2L10 14L7.5 9.5L2 8Z" stroke="#FFFFFF" stroke-width="1.6" stroke-linejoin="round"></path></svg>
    </span>
    <b>TelFlow</b>
    <span class="ver">v3.0</span>
    <span class="sep">•</span>
    <span class="note">نسخهٔ دسکتاپ محلی (Local-First) — داده و کلید روی همین کامپیوتر می‌ماند</span>
  </div>
  <div class="tb-right">
    <span class="chip ok" id="liveChip"><span class="dot" id="liveDot"></span>زنده</span>
  </div>
</div>
<div class="app">
  <aside class="sidebar">
    <div class="brand">
      <img src="/assets/logo.png" alt="MPP">
      <div><b id="brandName">تل‌فلو</b><span id="brandTagline">مرکز کنترل اتوماسیون</span></div>
    </div>
    <nav class="nav" id="nav" aria-label="منوی اصلی">
      <button class="grp" type="button" data-group="g-overview" data-first="overview"><span>داشبورد</span><span class="n">01</span></button>
      <div class="sub" data-group="g-overview">
        <button data-pane="overview" data-sub="نمای زندهٔ صف انتشار، شبکه و دستیار هوشمند"><span>داشبورد عملیاتی</span></button>
      </div>

      <button class="grp" type="button" data-group="g-customers" data-first="customers"><span>مدیریت مشتریان</span><span class="n">02</span></button>
      <div class="sub" data-group="g-customers">
        <button data-pane="customers" data-sub="همهٔ مشتریان با پلن، اعتبار و سهمیهٔ روزانه"><span>فهرست مشتریان</span></button>
        <button data-pane="quota" data-sub="دفتر اعتبار، سقف روزانه و مصرف امروز"><span>اعتبار و سهمیه</span></button>
        <button data-pane="plans" data-sub="تعرفه‌ها، قیمت و سقف هر پلن"><span>پلن‌ها و تعرفه</span></button>
      </div>

      <button class="grp" type="button" data-group="g-bots" data-first="bots"><span>مدیریت ربات‌ها</span><span class="n">03</span></button>
      <div class="sub" data-group="g-bots">
        <button data-pane="bots" data-sub="ربات‌های مدیر، توکن رمزنگاری‌شده و مدیران هر ربات"><span>ربات‌های مدیر</span></button>
        <button data-pane="subbots" data-sub="ربات‌های مشتری، منو، دکمه‌ها و پاسخ هوشمند"><span>ربات‌های مشتری</span></button>
      </div>

      <button class="grp" type="button" data-group="g-accounts" data-first="sessions"><span>حساب‌های تلگرام</span><span class="n">04</span></button>
      <div class="sub" data-group="g-accounts">
        <button data-pane="sessions" data-sub="نشست‌های شخصی MTProto، اتصال و خروج ایمن"><span>نشست‌های MTProto</span></button>
        <button data-pane="credentials" data-sub="جفت‌های api_id / api_hash؛ مقدار محرمانه هرگز نمایش داده نمی‌شود"><span>اعتبارنامه‌های API</span></button>
      </div>

      <button class="grp" type="button" data-group="g-groups" data-first="groups"><span>کانال‌ها و گروه‌ها</span><span class="n">05</span></button>
      <div class="sub" data-group="g-groups">
        <button data-pane="groups" data-sub="گروه‌های مقصد، تخصیص مشتری و ورود گروهی لینک‌ها"><span>گروه‌های مقصد</span></button>
        <button data-pane="links" data-sub="لینک‌های دعوت و وضعیت عضویت ربات"><span>لینک‌ها و عضویت</span></button>
        <button data-pane="gaps" data-sub="حفره‌های پیام در هر کانال مبدأ"><span>گسست‌های پیام</span></button>
      </div>

      <button class="grp" type="button" data-group="g-forward" data-first="routes"><span>مدیریت فوروارد</span><span class="n">06</span></button>
      <div class="sub" data-group="g-forward">
        <button data-pane="routes" data-sub="نگاشت کانال مبدأ به مقصد، سلامت تحویل و موتور هر پلتفرم"><span>مسیرهای انتشار</span></button>
      </div>

      <button class="grp" type="button" data-group="g-schedule" data-first="chains"><span>زمان‌بندی و زنجیره ارسال</span><span class="n">07</span></button>
      <div class="sub" data-group="g-schedule">
        <button data-pane="chains" data-sub="زنجیرهٔ تکرار و ارسال چندپیامی برای هر مشتری"><span>زنجیره‌های تکرار</span></button>
        <button data-pane="onboarding" data-sub="جذب مشترک، کانال اجباری و دسترسی مقصد"><span>جذب مشترک</span></button>
      </div>

      <button class="grp" type="button" data-group="g-queue" data-first="queue"><span>صف عملیات</span><span class="n">08</span></button>
      <div class="sub" data-group="g-queue">
        <button data-pane="queue" data-sub="تحویل‌های در انتظار، در حال ارسال، ناموفق و نرخ پردازش"><span>صف ارسال و تحویل</span><span class="badge-n" id="navQueueCount">—</span></button>
      </div>

      <button class="grp" type="button" data-group="g-collab" data-first="helpers"><span>همکاری با ما</span><span class="n">09</span></button>
      <div class="sub" data-group="g-collab">
        <button data-pane="helpers" data-sub="همیاران HELP، دسته‌بندی و وظیفهٔ جاری هر همکار"><span>همیاران</span></button>
        <button data-pane="moderation" data-sub="قواعد و رویدادهای پالایش محتوا"><span>مودریشن</span></button>
      </div>

      <button class="grp" type="button" data-group="g-errors" data-first="review"><span>گزارش خطاها</span><span class="n">10</span></button>
      <div class="sub" data-group="g-errors">
        <button data-pane="review" data-sub="تحویل‌هایی که تصمیم مدیر لازم دارند"><span>نیازمند بازبینی</span><span class="badge-n" id="navReviewCount">—</span></button>
      </div>

      <button class="grp" type="button" data-group="g-ai" data-first="ai"><span>دستیار هوشمند و رفع خطا</span><span class="n">11</span></button>
      <div class="sub" data-group="g-ai">
        <button data-pane="ai" data-sub="چت عیب‌یاب، کلید API، مدل و سقف مصرف"><span>چت عیب‌یاب و تعمیرکار</span></button>
      </div>

      <button class="grp" type="button" data-group="g-reports" data-first="audit"><span>گزارش‌ها و تاریخچه</span><span class="n">12</span></button>
      <div class="sub" data-group="g-reports">
        <button data-pane="audit" data-sub="دفتر ممیزی: چه کسی، چه زمانی، چه تغییری"><span>لاگ ممیزی</span></button>
        <button data-pane="metrics" data-sub="شمارنده‌های ۲۴ ساعت گذشته و نرخ پردازش"><span>متریک‌ها</span></button>
      </div>

      <button class="grp" type="button" data-group="g-settings" data-first="tunnels"><span>تنظیمات</span><span class="n">13</span></button>
      <div class="sub" data-group="g-settings">
        <button data-pane="tunnels" data-sub="تونل، هستهٔ xray، پروکسی و تست مسیر"><span>شبکه و تونل</span></button>
      </div>

      <button class="grp" type="button" data-group="g-mcc" data-first="mcc"><span>مرکز فرماندهی عضویت</span><span class="n">14</span></button>
      <div class="sub" data-group="g-mcc">
        <button data-pane="mcc" data-sub="شمارنده‌های زندهٔ گروه، ربات، عضویت و مأموریت"><span>داشبورد عضویت</span><span class="badge-n" id="navMccProblem">—</span></button>
        <button data-pane="mcc-bots" data-sub="افزودن، ویرایش، فعال‌سازی و بررسی سلامت توکن هر ربات"><span>فهرست ربات‌ها</span></button>
        <button data-pane="mcc-groups" data-sub="گروه‌ها با فیلتر وضعیت، ربات‌های ناقص و گزارش مشترکین"><span>فهرست گروه‌ها</span></button>
        <button data-pane="mcc-matrix" data-sub="جدول گروه × ربات با وضعیت هر خانه"><span>ماتریس عضویت</span></button>
        <button data-pane="mcc-tasks" data-sub="مأموریت‌های فعال، تکمیل‌شده، منقضی و نیازمند بررسی"><span>مرکز تخصیص</span></button>
        <button data-pane="mcc-analytics" data-sub="نرخ موفقیت، میانگین زمان تکمیل و گزارش‌های اشتباه"><span>تحلیل همکاری</span></button>
        <button data-pane="mcc-errors" data-sub="همهٔ خطاهای عضویت و گروه در یک جا"><span>مرکز خطاها</span><span class="badge-n" id="navMccErrors">—</span></button>
        <button data-pane="mcc-control" data-sub="بررسی سلامت، هم‌ترازی، تخصیص خودکار، کلیدها و ممیزی عضویت"><span>کنترل و هوش</span></button>
      </div>
    </nav>
    <div class="sidefoot">
      <div class="who"><span>مالک اصلی سیستم</span><span class="dot"></span></div>
      <div>حالت: <b id="sideMode">—</b></div>
      <div>کلید: <b id="sideKey">—</b></div>
      <div>پایتون: <b id="sidePy">—</b></div>
    </div>
  </aside>

  <div class="workspace">
    <header class="topbar">
      <div class="page-id">
        <h1 id="pageTitle">داشبورد عملیاتی</h1>
        <span class="sub" id="pageSub">نمای زندهٔ صف انتشار، شبکه و دستیار هوشمند</span>
        <span class="stamp" id="lastUpdate">در حال خواندن…</span>
      </div>
      <form class="search" role="search" data-search="global" onsubmit="return false">
        <input type="search" id="globalSearch" aria-label="جستجوی سراسری" placeholder="جستجوی مشتری، ربات، کانال یا مقصد…" autocomplete="off">
        <span class="key">Ctrl+K</span>
      </form>
      <div class="tb-actions">
        <span class="chip" id="modeChip">—</span>
        <span class="chip" id="tunnelChip">تونل: —</span>
        <button class="btn" data-act="refresh">به‌روزرسانی</button>
        <button class="btn danger" data-act="global-stop" id="stopBtn"><img src="/assets/kill_switch.png" alt=""><span id="stopLabel">توقف اضطراری</span></button>
      </div>
    </header>

    <main id="content">
      <section class="pane active" id="pane-overview">
        <img class="banner" src="/assets/banner.png" alt="MPP operations">
        <div class="pane-head">
          <div>
            <h2>پایپ‌لاین هوشمند و مرکز عملیات</h2>
            <p>تصویر زنده از موتور واقعی: صف ارسال، سلامت ربات/تونل/سشن، وضعیت مشتریان و آخرین رویدادهای ممیزی. همه داده‌ها از <span class="mono">/api/console</span> خوانده می‌شوند.</p>
          </div>
          <button class="btn" data-act="refresh">تازه‌سازی</button>
        </div>
        <div class="grid kpis" id="overviewKpis"></div>
        <div class="grid kpis" id="overviewQueueKpis"></div>
        <div class="split">
          <div class="panel">
            <div class="head"><b>کنسول استریم زنده</b><span class="note" id="streamCount">—</span></div>
            <div class="body"><div class="stream" id="liveStream"></div></div>
          </div>
          <div class="panel">
            <div class="head"><b>وضعیت سامانه</b></div>
            <div class="body"><div class="kv" id="systemKv"></div></div>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-bots">
        <div class="pane-head"><div><h2>ربات‌های تلگرام</h2><p>توکن فقط به‌صورت رمزنگاری‌شده ذخیره می‌شود؛ در هیچ خروجی‌ای نمایش داده نمی‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>افزودن ربات</b></div>
          <div class="body">
            <form class="form" data-form="bot-add">
              <div class="field"><label>نام</label><input type="text" name="name" required autocomplete="off"></div>
              <div class="field"><label>توکن</label><input type="password" name="token" required autocomplete="new-password"></div>
              <button class="btn primary" type="submit">افزودن ربات</button>
            </form>
            <div class="hint">بررسی getMe پس از افزودن انجام می‌شود؛ در حالت آفلاین به‌عنوان unverified ذخیره می‌شود. منوی هر ربات (‎/start‎ و /menu) فقط وقتی جواب می‌دهد که ربات فعال/تأییدشده باشد و برنامه در حالت واقعی با ارسال تأییدشده اجرا شود (نه Mock). با دکمهٔ «مدیران» شناسهٔ عددی مدیران بیشتری برای همان ربات اضافه یا حذف کن.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>مدیران ربات</b><span class="note">شناسهٔ عددی تلگرام</span></div>
          <div class="body">
            <form class="form" data-form="bot-admin-add">
              <div class="field"><label>ربات</label><select name="account_id" id="botAdminBot" required></select></div>
              <div class="field"><label>شناسهٔ عددی مدیر</label><input type="text" name="telegram_user_id" inputmode="numeric" placeholder="مثلاً 123456789" required></div>
              <button class="btn primary" type="submit">افزودن مدیر</button>
            </form>
            <div class="hint" id="botAdminMsg">یک ربات انتخاب کن تا مدیرانش را ببینی.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>فهرست ربات‌ها</b><span class="note" id="botsCount">—</span></div>
          <div class="toolbar"><input type="search" data-search="botsBody" placeholder="جستجو در نام یا یوزرنیم…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>نام</th><th>وضعیت</th><th>فعال</th><th>توکن</th><th>مقاصد</th><th>عملیات</th></tr></thead><tbody id="botsBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-credentials">
        <div class="pane-head"><div><h2>اعتبارنامه‌های API تلگرام</h2><p>جفت api_id / api_hash برای سشن‌های شخصی. هش با AES-GCM رمز می‌شود و فقط ماسک نمایش داده می‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>افزودن اعتبارنامه</b></div>
          <div class="body">
            <form class="form" data-form="cred-add">
              <div class="field"><label>برچسب</label><input type="text" name="label" required></div>
              <div class="field"><label>api_id</label><input type="number" name="api_id" min="1" required></div>
              <div class="field"><label>api_hash</label><input type="password" name="api_hash" required autocomplete="new-password"></div>
              <button class="btn primary" type="submit">ذخیره</button>
            </form>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>فهرست اعتبارنامه‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="credBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>برچسب</th><th>api_id</th><th>api_hash</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody id="credBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-tunnels">
        <div class="pane-head"><div><h2><img class="hico" src="/assets/xray.png" alt="">تونل و پروکسی</h2><p>پروفایل‌های VLESS/VMess/Trojan. رشته اتصال هرگز در پاسخ‌ها یا این صفحه نمایش داده نمی‌شود.</p></div></div>
        <div class="panel"><div class="body"><div class="kv"><div><span>سپر ضد-نشت</span><b><img class="hico" src="/assets/fail_closed.png" alt="">Fail-Closed</b></div></div></div></div>
        <div class="grid kpis" id="tunnelKpis"></div>
        <div class="panel">
          <div class="head"><b>راهنمای اتصال تونل</b><span class="note">وضعیت واقعی لیسنر و هسته</span></div>
          <div class="body"><div class="kv" id="tunnelGuide"></div></div>
        </div>
        <div class="panel">
          <div class="head"><b>هستهٔ xray</b><span class="note" id="tunnelCoreState">—</span></div>
          <div class="body">
            <button class="btn primary" type="button" data-act="tunnel-core-install">نصب / به‌روزرسانی خودکار xray</button>
            <div class="hint" id="tunnelCoreMsg">آخرین نسخهٔ رسمی xray برای این سیستم را دانلود و در <span class="mono">tools/xray</span> می‌گذارد. بعد از پیست کانفیگ، دکمهٔ «اتصال» بدون کار دستی هسته را اجرا می‌کند.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>افزودن پروفایل تونل (پیست گروهی)</b><span class="note">هر خط یک لینک</span></div>
          <div class="body">
            <div class="hint">۱) لینک‌های <span class="mono">vless://</span> / <span class="mono">vmess://</span> / <span class="mono">trojan://</span> را کپی کن (چندتا هم باشند مجاز است). ۲) اینجا پیست کن و «ذخیرهٔ همه» را بزن. ۳) در جدول پایین یک پروفایل را «فعال‌سازی» و بعد «اتصال» کن؛ «آزمون» سلامت اتصال را نشان می‌دهد.</div>
            <form class="form" data-form="tunnel-import">
              <div class="field" style="width:100%"><label>رشته‌های تونل (هر خط یک لینک)</label><textarea name="text" rows="6" required class="mono" style="width:100%" placeholder="vless://uuid@host:443?...&#10;vless://uuid@host:443?..."></textarea></div>
              <button class="btn" type="button" data-act="tunnel-clipboard">خواندن از کلیپ‌بورد</button>
              <button class="btn primary" type="submit">ذخیرهٔ همه</button>
            </form>
            <div class="hint" id="tunnelImportResult">—</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>پروفایل‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="tunnelBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>نام</th><th>پروتکل</th><th>سرور</th><th>وضعیت</th><th>پینگ</th><th>عملیات</th></tr></thead><tbody id="tunnelBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-sessions">
        <div class="pane-head"><div><h2><img class="hico" src="/assets/telethon.png" alt="">سشن‌های شخصی Telethon</h2><p>هر سشن فایل SQLite مستقل، اعتبارنامه و تونل خودش را دارد. وضعیت سلامت از دیتابیس خوانده می‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>ورود با شماره و کد</b><span class="note">۱) شماره ← ۲) کد</span></div>
          <div class="body">
            <form class="form" data-form="login-start">
              <div class="field"><label>شمارهٔ تلگرام</label><input type="tel" name="phone" placeholder="+98…" autocomplete="off"></div>
              <button class="btn primary" type="submit">ارسال کد</button>
              <div class="field"><label>کد ورود</label><input type="password" name="code" autocomplete="one-time-code"></div>
              <button class="btn" type="submit" data-login="code">تأیید کد</button>
              <div class="field"><label>رمز دومرحله‌ای (اختیاری)</label><input type="password" name="password"></div>
              <button class="btn" type="submit" data-login="password">تأیید رمز</button>
            </form>
            <div class="hint" id="loginMsg">وضعیت ورود: —</div>
          </div>
        </div>
        <details class="panel">
          <summary class="head"><b>ثبت سشن جدید و تنظیم اتصال</b><span class="note">اعتبارنامه / تونل — پیشرفته</span></summary>
          <div class="body">
            <form class="form" data-form="session-add">
              <div class="field"><label>برچسب</label><input type="text" name="label" required></div>
              <div class="field"><label>اعتبارنامه (اختیاری)</label><select name="credential_id" id="sessionCredential"></select></div>
              <div class="field"><label>تونل</label><select name="tunnel_profile_id" id="sessionTunnel"></select></div>
              <button class="btn primary" type="submit">ثبت سشن</button>
            </form>
            <form class="form" data-form="session-attach" style="margin-top:10px">
              <div class="field"><label>سشن</label><select name="account_id" id="sessionAccount" required></select></div>
              <div class="field"><label>اعتبارنامه جدید</label><select name="credential_id" id="sessionCredential2"></select></div>
              <div class="field"><label>تونل جدید (خالی = سراسری)</label><select name="tunnel_profile_id" id="sessionTunnel2"></select></div>
              <button class="btn" type="button" data-act="session-attach-cred">اتصال اعتبارنامه</button>
              <button class="btn" type="button" data-act="session-attach-tunnel">اتصال تونل</button>
            </form>
            <div class="hint">شمارهٔ ثبت‌شده همان شماره‌ای است که بالا وارد می‌کنی (ماسک ذخیره می‌شود).</div>
          </div>
        </details>
        <div class="panel">
          <div class="head"><b>فهرست سشن‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="sessionBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>برچسب</th><th>اعتبارنامه</th><th>تونل</th><th>وضعیت</th><th>فایل</th><th>عملیات</th></tr></thead><tbody id="sessionBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-customers">
        <div class="pane-head"><div><h2>مشتریان</h2><p>اعتبار، وضعیت اشتراک، پلن و سهمیه روزانه. هر تغییر در audit_logs ثبت می‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>فهرست مشتریان</b><span class="note" id="customersCount">—</span></div>
          <div class="toolbar"><input type="search" data-search="customerBody" placeholder="جستجو در کد/نام…"></div>
          <div class="table-wrap"><table><thead><tr><th>نام مشتری</th><th>وضعیت</th><th>پلن</th><th>اعتبار</th><th>گروه‌ها</th><th>دقیقه</th><th>عملیات</th></tr></thead><tbody id="customerBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-plans">
        <div class="pane-head"><div><h2>پلن‌های اشتراک</h2><p>سقف گروه هر پلن هنگام انتخاب گروه‌ها اعمال می‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>ایجاد / ویرایش پلن</b></div>
          <div class="body">
            <form class="form" data-form="plan-save">
              <div class="field"><label>کد</label><input type="text" name="code" required></div>
              <div class="field"><label>نام</label><input type="text" name="name"></div>
              <div class="field"><label>سقف گروه (0 = نامحدود)</label><input type="number" name="group_limit" min="0" value="0"></div>
              <div class="field"><label>قیمت (تومان)</label><input type="number" name="price_toman" min="0" value="0"></div>
              <button class="btn primary" type="submit">ذخیره پلن</button>
            </form>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>پلن‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="planBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>کد</th><th>نام</th><th>سقف گروه</th><th>قیمت (تومان)</th><th>فعال</th></tr></thead><tbody id="planBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-groups">
        <div class="pane-head"><div><h2>گروه‌ها و مقاصد</h2><p>انتخاب گروه برای مشتری با سقف پلن و وضعیت واقعی تحویل.</p></div></div>
        <div class="panel">
          <div class="head"><b>افزودن گروهی لینک‌ها</b><span class="note">هر خط یک گروه</span></div>
          <div class="body">
            <form class="form" data-form="destination-import">
              <div class="field"><label>ربات ارسال</label><select name="account_id" id="destImportBot"></select></div>
              <div class="field" style="width:100%"><label>لینک‌ها / شناسه‌ها (هر خط یکی)</label><textarea name="text" rows="5" required class="mono" style="width:100%" placeholder="https://t.me/mygroup&#10;@mygroup | عنوان دلخواه&#10;-1001234567890&#10;https://t.me/+AbCdEf"></textarea></div>
              <button class="btn" type="button" data-act="dest-clipboard">خواندن از کلیپ‌بورد</button>
              <button class="btn primary" type="submit">افزودن همه</button>
            </form>
            <div class="hint" id="destImportResult">لینک عمومی (<span class="mono">t.me/name</span> یا <span class="mono">@name</span>)، آیدی عددی، و لینک دعوت خصوصی (<span class="mono">t.me/+…</span>) پذیرفته می‌شود. با <span class="mono">|</span> می‌توانی عنوان بدهی.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>تخصیص گروه به مشتری</b></div>
          <div class="body">
            <div class="form">
              <div class="field"><label>مشتری</label><select id="groupCustomer"></select></div>
              <div class="field"><label>گروه‌ها</label><button class="btn" data-act="groups-load">بارگذاری فهرست</button></div>
              <div class="field"><label>اعمال</label><button class="btn primary" data-act="groups-apply">ذخیره انتخاب</button></div>
            </div>
            <div class="checklist" id="groupList" style="margin-top:8px"></div>
            <div class="hint" id="groupHint">ابتدا مشتری را انتخاب کنید.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>همه مقاصد</b><span class="note" id="destCount">—</span></div>
          <div class="toolbar"><input type="search" data-search="destBody" placeholder="جستجو در نام/شناسه…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>مقصد</th><th>نوع</th><th>وضعیت</th><th>عامل</th><th>پارک‌شده</th><th>عملیات</th></tr></thead><tbody id="destBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-queue">
        <div class="pane-head"><div><h2>صف و تحویل</h2><p>آخرین مرسوله‌ها و فشار صف؛ ارسال به‌صورت سریال و با محدودیت نرخ انجام می‌شود.</p></div></div>
        <div class="grid kpis" id="queueKpis"></div>
        <div class="panel">
          <div class="head"><b>آخرین تحویل‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="deliveryBody" placeholder="جستجو در مقصد/وضعیت…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>مقصد</th><th>وضعیت</th><th>تلاش</th><th>خطا</th><th>پیام</th><th>زمان</th></tr></thead><tbody id="deliveryBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-review">
        <div class="pane-head"><div><h2>مرکز بازبینی مدیر</h2><p>مرسوله‌های پارک‌شده؛ تأیید آن‌ها را به صف برمی‌گرداند و رد کردن پایان کار است.</p></div></div>
        <div class="panel">
          <div class="head"><b>در انتظار تصمیم</b><span class="note" id="reviewCount">—</span></div>
          <div class="toolbar"><input type="search" data-search="reviewBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>مقصد</th><th>علت</th><th>پیام</th><th>تصمیم</th></tr></thead><tbody id="reviewBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-moderation">
        <div class="pane-head"><div><h2>مودریشن محتوا</h2><p>قواعد قبل از صف اجرا می‌شوند. خاموش یا روشن کردن قاعده و علامت‌گذاری رویداد بازبینی‌شده در لاگ ممیزی ثبت می‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>قواعد</b></div>
          <div class="toolbar"><input type="search" data-search="ruleBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>نام</th><th>نوع</th><th>اقدام</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody id="ruleBody"></tbody></table></div>
        </div>
        <div class="panel">
          <div class="head"><b>رویدادها</b></div>
          <div class="toolbar"><input type="search" data-search="eventBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>دسته</th><th>اقدام</th><th>قاعده</th><th>مشتری</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody id="eventBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-helpers">
        <div class="pane-head"><div><h2>همکاران HELP-2026</h2><p>ثبت همکار، تخصیص دسته وظایف و پیگیری وضعیت هر وظیفه.</p></div></div>
        <div class="panel">
          <div class="head"><b>ثبت همکار</b></div>
          <div class="body">
            <form class="form" data-form="helper-add">
              <div class="field"><label>شناسه تلگرام</label><input type="text" name="telegram_user_id" required></div>
              <div class="field"><label>یوزرنیم</label><input type="text" name="username"></div>
              <div class="field"><label>نام</label><input type="text" name="full_name"></div>
              <button class="btn primary" type="submit">ثبت</button>
            </form>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>همکاران</b></div>
          <div class="toolbar"><input type="search" data-search="helperBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>شناسه</th><th>یوزرنیم</th><th>وضعیت</th><th>تکمیل‌شده</th><th>دسته</th><th>عملیات</th></tr></thead><tbody id="helperBody"></tbody></table></div>
        </div>
        <div class="panel">
          <div class="head"><b>وظایف</b></div>
          <div class="toolbar"><input type="search" data-search="helperTaskBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>همکار</th><th>مقصد</th><th>وضعیت</th><th>خطا</th></tr></thead><tbody id="helperTaskBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-chains">
        <div class="pane-head"><div><h2>زنجیره تکرار</h2><p>هر زنجیره فقط در گروه‌های خود مشتری اجرا می‌شود و قبل از صف از مودریشن عبور می‌کند.</p></div></div>
        <div class="panel">
          <div class="head"><b>ایجاد زنجیره</b></div>
          <div class="body">
            <form class="form" data-form="chain-add">
              <div class="field"><label>مشتری</label><select name="customer_id" id="chainCustomer" required></select></div>
              <div class="field"><label>نام</label><input type="text" name="name"></div>
              <div class="field"><label>فاصله (دقیقه)</label><input type="number" name="interval_minutes" min="1" value="15"></div>
              <button class="btn primary" type="submit">ایجاد</button>
            </form>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>زنجیره‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="chainBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>مشتری</th><th>نام</th><th>فاصله</th><th>پیام‌ها</th><th>اجرا شده</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody id="chainBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-quota">
        <div class="pane-head"><div><h2>اعتبار و سهمیه</h2><p>افزایش/کاهش اعتبار و تنظیم سهمیه روزانه؛ اعمال فوری روی گیت ارسال.</p></div></div>
        <div class="panel">
          <div class="head"><b>تنظیمات مشتری</b></div>
          <div class="body">
            <form class="form" data-form="quota-save">
              <div class="field"><label>مشتری</label><select name="customer_id" id="quotaCustomer" required></select></div>
              <div class="field"><label>سهمیه روزانه (0 = نامحدود)</label><input type="number" name="daily_limit" min="0" value="0"></div>
              <div class="field"><label>فعال</label><label class="note"><input type="checkbox" name="enabled" checked> سهمیه روزانه اعمال شود</label></div>
              <button class="btn primary" type="submit">ذخیره سهمیه</button>
            </form>
            <form class="form" data-form="quota-credit" style="margin-top:10px">
              <div class="field"><label>مشتری</label><select name="customer_id" id="quotaCustomer2" required></select></div>
              <div class="field"><label>تغییر اعتبار</label><input type="number" name="delta" value="100"></div>
              <div class="field"><label>دلیل</label><input type="text" name="reason" placeholder="شارژ دستی"></div>
              <button class="btn primary" type="submit">اعمال اعتبار</button>
            </form>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>نمای سهمیه‌ها</b></div>
          <div class="toolbar"><input type="search" data-search="quotaBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>نام مشتری</th><th>اعتبار</th><th>ارسال کل</th><th>سهمیه روزانه</th><th>مصرف امروز</th></tr></thead><tbody id="quotaBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-links">
        <div class="pane-head"><div><h2>لینک‌های کاتالوگ</h2><p>لینک‌های کشف‌شده و وضعیت عضویت. لینک‌ها فقط با http(s) رندر می‌شوند.</p></div></div>
        <div class="panel">
          <div class="head"><b>فهرست</b></div>
          <div class="toolbar"><input type="search" data-search="linkBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>لینک</th><th>وضعیت</th><th>عضویت سیستمی</th><th>زمان</th></tr></thead><tbody id="linkBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-gaps">
        <div class="pane-head"><div><h2>گسست‌های منبع</h2><p>پیام‌های جاافتاده بین دو شناسه. بستن گسست فقط پس از بررسی دستی.</p></div></div>
        <div class="panel">
          <div class="head"><b>گسست‌های باز</b></div>
          <div class="toolbar"><input type="search" data-search="gapBody" placeholder="جستجو…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>منبع</th><th>بعد از</th><th>قبل از</th><th>تعداد</th><th>عملیات</th></tr></thead><tbody id="gapBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-metrics">
        <div class="pane-head"><div><h2>متریک‌ها</h2><p>شمارنده‌های ۲۴ ساعت گذشته از دیتابیس محلی.</p></div></div>
        <div class="grid kpis" id="metricKpis"></div>
        <div class="panel">
          <div class="head"><b>جزئیات</b></div>
          <div class="body"><div class="kv" id="metricKv"></div></div>
        </div>
        <div class="panel">
          <div class="head"><b>محدودیت نرخ ارسال</b></div>
          <div class="body">
            <div class="kv" id="rateKv"></div>
            <div class="hint">این مقادیر از محدودکننده نرخ زنده خوانده می‌شوند؛ حالت تطبیقی پس از FloodWait فاصله ارسال را خودکار افزایش می‌دهد.</div>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-audit">
        <div class="pane-head"><div><h2>لاگ ممیزی</h2><p>هر عملیات کنسول با actor و مقدار قبلی/جدید ثبت می‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>آخرین رویدادها</b></div>
          <div class="toolbar"><input type="search" data-search="auditBody" placeholder="جستجو در action/actor…"></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>زمان</th><th>actor</th><th>action</th><th>هدف</th><th>جزئیات</th></tr></thead><tbody id="auditBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-subbots">
        <div class="pane-head"><div><h2>ربات‌ساز یک‌کلیکی زیرمجموعه</h2><p>توکن را وارد کن: ربات با getMe تأیید، دستورها (setMyCommands) تنظیم، وب‌هوک حذف و موتور Polling زنده روشن می‌شود. منو، دکمه‌ها و پاسخ‌ها همین‌جا قابل ویرایش هستند.</p></div></div>
        <div class="panel">
          <div class="head"><b>ساخت ربات جدید</b></div>
          <div class="body">
            <form class="form" data-form="subbot-create">
              <div class="field"><label>نام نمایشی</label><input type="text" name="name" required autocomplete="off"></div>
              <div class="field"><label>توکن BotFather</label><input type="password" name="token" required autocomplete="new-password"></div>
              <button class="btn primary" type="submit">تأیید، ساخت و راه‌اندازی</button>
            </form>
            <div class="hint">دستورهای /start، /help، /panel و /status به‌صورت خودکار تنظیم می‌شوند. توکن فقط رمزنگاری‌شده ذخیره می‌شود.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>ربات‌های زیرمجموعه</b><button class="btn sm primary" data-act="subbot-start-all">▶️ روشن کردن همه ربات‌ها</button><button class="btn sm" data-act="subbot-branding-sync">♻️ همگام‌سازی متن رسمی</button><button class="btn sm" data-act="subbot-profile-apply">🎭 اعمال نام و عکس پروفایل</button><span class="note" id="subBotsCount">—</span></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>ربات</th><th>وضعیت</th><th>پاسخ هوشمند</th><th>Polling</th><th>منو/دکمه</th><th>پاسخ‌ها</th><th>خطا</th><th>عملیات</th></tr></thead><tbody id="subBotBody"></tbody></table></div>
        </div>
        <div class="panel" id="subbotEditorPanel" style="display:none">
          <div class="head"><b>ویرایش منو و دکمه‌ها</b><span class="note" id="subEditorName">—</span></div>
          <div class="body">
            <form class="form" data-form="subbot-save" id="subbotSaveForm">
              <input type="hidden" name="account_id">
              <div class="field" style="width:100%"><label>پیام خوش‌آمدگویی</label><textarea name="welcome" rows="3" style="width:100%"></textarea></div>
              <div class="field" style="width:100%"><label>دستورها (هر خط: start|شروع)</label><textarea name="commands" rows="4" style="width:100%"></textarea></div>
              <div class="field" style="width:100%"><label>منوها (JSON: id/title/text)</label><textarea name="menus" rows="4" class="mono" style="width:100%"></textarea></div>
              <button class="btn primary" type="submit">ذخیره و اعمال روی تلگرام</button>
              <button class="btn" type="button" data-act="subbot-welcome-reset">♻️ متن رسمی</button>
              <button class="btn" type="button" data-act="subbot-cancel">بستن</button>
            </form>
            <div class="head" style="margin-top:12px"><b>دکمه‌ها</b><span class="note">Reply و Inline، پاسخ و زیرمنو</span></div>
            <div class="table-wrap"><table><thead><tr><th>متن</th><th>کیبورد</th><th>اکشن</th><th>منو</th><th>هدف/زیرمنو</th><th>پاسخ</th><th></th></tr></thead><tbody id="subButtonBody"></tbody></table></div>
            <form class="form" data-form="subbot-button" style="margin-top:8px">
              <div class="field"><label>متن دکمه</label><input type="text" name="label" required></div>
              <div class="field"><label>کیبورد</label><select name="keyboard"><option value="reply">ReplyKeyboard</option><option value="inline">InlineKeyboard</option></select></div>
              <div class="field"><label>اکشن</label><select name="action"><option value="text">پاسخ متنی</option><option value="menu">زیرمنو</option><option value="url">لینک</option></select></div>
              <div class="field"><label>منوی میزبان</label><input type="text" name="menu" value="main" size="8"></div>
              <div class="field"><label>هدف (id منو یا URL)</label><input type="text" name="target"></div>
              <div class="field"><label>پاسخ</label><input type="text" name="response"></div>
              <button class="btn" type="submit">افزودن دکمه</button>
            </form>
            <div class="hint">دکمه‌ها تا زمان ذخیره فقط در همین صفحه هستند؛ سپس کل منو یک‌جا اعمال می‌شود.</div>
          </div>
        </div>
      </section>
      <section class="pane" id="pane-onboarding">
        <div class="pane-head"><div><h2>جذب مشترک (Onboarding)</h2><p>هر مشترک تا وقتی دو ربات اختصاصی متفاوت با getMe تأیید نشوند، عضویتش با getChatMember در کانال رسمی تأیید نشود و رضایت صریحش ثبت نشود، اجازهٔ ارسال ندارد. تشخیص ناشی از خطا، عضویت را تأیید نمی‌کند.</p></div></div>
        <div class="panel">
          <div class="head"><b>سیاست کانال اجباری</b><span class="note">فقط مدیر مجاز</span></div>
          <div class="body">
            <form class="form" data-form="onb-policy">
              <div class="field"><label>کانال رسمی (@username یا -100…)</label><input type="text" name="chat_ref" required autocomplete="off"></div>
              <div class="field"><label>شناسهٔ ربات بررسی‌کننده</label><input type="number" name="verifier_account_id" min="0" required></div>
              <div class="field"><label>سیاست</label><select name="enabled"><option value="1">فعال</option><option value="0">غیرفعال</option></select></div>
              <button class="btn primary" type="submit">ذخیرهٔ سیاست</button>
            </form>
            <div class="hint" id="onbPolicyHint">—</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>ثبت شرایط یک مشترک</b><span class="note">شناسه، رضایت، توکن دو ربات</span></div>
          <div class="body">
            <form class="form" data-form="onb-start">
              <div class="field"><label>مشتری</label><select id="onbCustomer" name="customer_id" required></select></div>
              <div class="field"><label>شناسهٔ عددی تلگرام</label><input type="text" name="telegram_user_id" required autocomplete="off"></div>
              <div class="field"><label>یوزرنیم (اختیاری)</label><input type="text" name="username" autocomplete="off"></div>
              <button class="btn" type="submit">ثبت شناسه</button>
            </form>
            <form class="form" data-form="onb-consent">
              <div class="field"><label>مشتری</label><select id="onbConsentCustomer" name="customer_id" required></select></div>
              <div class="field"><label>رضایت صریح اتصال ربات‌ها</label><select name="consent"><option value="1">ثبت رضایت</option></select></div>
              <button class="btn" type="submit">ثبت رضایت</button>
            </form>
            <form class="form" data-form="onb-bot">
              <div class="field"><label>مشتری</label><select id="onbBotCustomer" name="customer_id" required></select></div>
              <div class="field"><label>اسلات</label><select name="slot"><option value="1">ربات ۱</option><option value="2">ربات ۲</option></select></div>
              <div class="field"><label>توکن BotFather</label><input type="password" name="token" required autocomplete="new-password"></div>
              <button class="btn primary" type="submit">تأیید با getMe و اتصال</button>
            </form>
            <div class="hint">توکن فقط رمزنگاری‌شده (AES-GCM) ذخیره می‌شود؛ در جدول و لاگ فقط وضعیت دیده می‌شود. جایگزینی توکن یا قطع ربات از ستون عملیات همان ردیف انجام می‌شود.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>وضعیت جذب مشترکین</b><span class="note" id="onbCount">—</span><button class="btn" type="button" data-act="onb-verify-all">بازبینی همه</button></div>
          <div class="table-wrap"><table><thead><tr><th>مشتری</th><th>تلگرام</th><th>ربات ۱</th><th>ربات ۲</th><th>کانال</th><th>رضایت</th><th>وضعیت</th><th>آخرین خطا</th><th>دسترسی مقصد</th><th>عملیات</th></tr></thead><tbody id="onboardingBody"></tbody></table></div>
        </div>
      </section>

      <section class="pane" id="pane-routes">
        <div class="pane-head"><div><h2>مسیرهای انتشار</h2><p>یک کانال مبدأ و چند مقصد ترکیبی: گروه‌های تلگرام، استوری اینستاگرام و کانال روبیکا. هر مقصد یک تحویل جدا دارد، پس خطای یک پلتفرم بقیه را متوقف نمی‌کند.</p></div><button class="btn" type="button" data-act="route-health">بازخوانی سلامت</button></div>
        <div class="panel">
          <div class="head"><b>موتورهای انتشار</b><span class="note" id="engineCount">—</span></div>
          <div class="body"><div class="kv" id="engineHealth"></div></div>
        </div>
        <div class="panel">
          <div class="head"><b>مسیر جدید</b></div>
          <div class="body">
            <form class="form" data-form="route-add">
              <div class="field"><label>عنوان مسیر</label><input type="text" name="title" placeholder="خبر کانال به سه پلتفرم" autocomplete="off"></div>
              <div class="field"><label>کانال مبدأ (@name یا -100…)</label><input type="text" name="source_channel" list="routeSourceList" required autocomplete="off"><datalist id="routeSourceList"></datalist></div>
              <div class="field"><label>نوع انتشار</label><select name="publication_type"><option value="channel_post">پست کانال</option><option value="story">استوری</option></select></div>
              <div class="field"><label>مشترک (اختیاری)</label><select id="routeCustomer" name="customer_id"></select></div>
              <button class="btn primary" type="submit">ساخت مسیر</button>
            </form>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>مقصدهای موجود (تیک بزن)</b><span class="note">افزودن گروهی به مسیر انتخاب‌شده</span></div>
          <div class="body">
            <div class="checklist" id="routeExisting"></div>
            <button class="btn primary" type="button" data-act="route-add-checked">افزودن تیک‌خورده‌ها</button>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>مسیرها و وضعیت تحویل</b><span class="note" id="routeSummary">—</span></div>
          <div class="table-wrap"><table><thead><tr><th>#</th><th>عنوان</th><th>مبدأ</th><th>نوع</th><th>فعال</th><th>سالم / مسدود / در صف</th><th>عملیات</th></tr></thead><tbody id="routeBody"></tbody></table></div>
        </div>
        <div class="panel">
          <div class="head"><b>مقصدهای مسیر</b><span class="note" id="routeDestTitle">—</span></div>
          <div class="body">
            <form class="form" data-form="route-destination">
              <div class="field"><label>مسیر</label><select name="route_id" id="routeDestRoute" required></select></div>
              <div class="field"><label>پلتفرم</label><select name="platform"><option value="telegram">تلگرام</option><option value="instagram">اینستاگرام</option><option value="rubika">روبیکا</option></select></div>
              <div class="field"><label>نوع مقصد</label><select name="destination_type"><option value="group">گروه</option><option value="channel">کانال</option><option value="story">استوری</option></select></div>
              <div class="field"><label>شناسهٔ مقصد (@name / -100… / IG ID)</label><input type="text" name="external_id" required autocomplete="off"></div>
              <div class="field"><label>عنوان (اختیاری)</label><input type="text" name="title" autocomplete="off"></div>
              <button class="btn primary" type="submit">افزودن مقصد</button>
            </form>
            <div class="table-wrap"><table><thead><tr><th>پلتفرم</th><th>نوع</th><th>مقصد</th><th>فعال</th><th>آخرین تحویل</th><th>خطا</th><th>عملیات</th></tr></thead><tbody id="routeDestBody"></tbody></table></div>
          </div>
        </div>
      </section>
      <section class="pane" id="pane-ai">
        <div class="pane-head"><div><h2>دستیار عیب‌یاب و تعمیرکار</h2><p>مشکل را فارسی بنویس؛ دستیار خلاصهٔ سلامت، خطاهای اخیر، تونل، سشن‌ها و صف را می‌خواند و در صورت نیاز خودش تعمیر می‌کند. هر اقدام در audit ثبت می‌شود و هیچ کلید/توکنی ارسال نمی‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>تنظیمات هوش مصنوعی (OpenAI-Compatible)</b><span class="note" id="aiState">—</span></div>
          <div class="body">
            <form class="form" data-form="ai-settings">
              <div class="field"><label>Base URL</label><input id="aiBase" placeholder="https://api.openai.com/v1"></div>
              <div class="field"><label>API Key (رمزنگاری‌شده)</label><input id="aiKey" type="password" autocomplete="off" placeholder="برای تغییر وارد کنید"></div>
              <div class="field"><label>نام مدل</label><input id="aiModel" placeholder="gpt-4o-mini"></div>
              <button class="btn primary" type="button" id="aiSave">ذخیره تنظیمات</button>
              <button class="btn" type="button" id="aiTest">تست اتصال هوش مصنوعی</button>
            </form>
            <div class="hint" id="aiMsg">—</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>چت عیب‌یاب</b><span class="note">مثال: «چرا ارسال‌ها متوقف شده؟» یا «خطای تونل را رفع کن»</span></div>
          <div class="body">
            <div id="aiChatLog" style="display:grid;gap:8px;max-height:420px;overflow:auto;padding:2px"></div>
            <div class="form" style="margin-top:10px">
              <div class="field" style="width:100%"><label>مشکل را بنویس</label><textarea id="aiMessage" rows="3" style="width:100%" placeholder="مثلاً چرا ارسال‌ها متوقف شده؟"></textarea></div>
              <button class="btn primary" type="button" id="aiSend">ارسال به دستیار</button>
              <button class="btn sm" type="button" id="aiClear">پاک کردن گفت‌وگو</button>
            </div>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc">
        <div class="pane-head">
          <div>
            <h2>داشبورد عضویت</h2>
            <p>همهٔ شمارنده‌ها از جدول‌های واقعی <span class="mono">coop_groups</span>، <span class="mono">coop_bots</span>، <span class="mono">bot_group_memberships</span> و <span class="mono">coop_tasks</span> خوانده می‌شوند؛ هیچ عددی نمونه یا ساختگی نیست.</p>
          </div>
          <button class="btn" data-mcc="reload" data-view="summary">تازه‌سازی</button>
        </div>
        <p class="note" id="mccNotice" style="display:none;color:#ffb3b3;margin:0 0 10px"></p>
        <div class="grid kpis" id="mccKpis"></div>
        <div class="panel">
          <div class="head"><b>راهنمای شمارنده‌ها</b></div>
          <div class="body">
            <p class="note">«عضویت‌های موردنیاز» = گروه‌های فعال × ربات‌های فعال. «تأییدشده»، «ناقص» و «نامشخص» از ستون وضعیت ماتریس می‌آیند. «گروه مشکل‌دار» گروهی است که هنوز همهٔ ربات‌های فعال در آن تأیید نشده‌اند. «همکاران فعال» کسانی هستند که وضعیت فعال دارند و در ۳۰ روز گذشته فعالیت داشته‌اند.</p>
            <p class="note" id="mccSummaryNote"></p>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-bots">
        <div class="pane-head"><div><h2>فهرست ربات‌ها</h2><p>افزودن، ویرایش نام، فعال/غیرفعال‌سازی و بررسی سلامت توکن. توکن فقط رمزنگاری‌شده ذخیره می‌شود و در هیچ پاسخ یا صفحه‌ای دیده نمی‌شود.</p></div></div>
        <div class="panel">
          <div class="head"><b>افزودن ربات</b></div>
          <div class="body">
            <form class="form" data-form="mcc-bot-add">
              <div class="field"><label>نام نمایشی</label><input type="text" name="name" required autocomplete="off"></div>
              <div class="field"><label>توکن</label><input type="password" name="token" required autocomplete="new-password"></div>
              <div class="field"><label><input type="checkbox" id="mccAllowTelegram"> اجازهٔ تماس واقعی با تلگرام</label></div>
              <button class="btn primary" type="submit">افزودن ربات</button>
            </form>
            <div class="hint">بدون تیک «اجازهٔ تماس واقعی با تلگرام»، ربات ذخیره می‌شود ولی تأییدنشده و غیرفعال می‌ماند و هیچ درخواستی به تلگرام نمی‌رود.</div>
          </div>
        </div>
        <div class="panel">
          <div class="toolbar">
            <input type="search" id="mccBotSearch" placeholder="جستجوی نام یا یوزرنیم ربات…" aria-label="جستجوی ربات">
            <select id="mccBotState" aria-label="وضعیت ربات"><option value="all">همه</option><option value="active">فعال</option><option value="inactive">غیرفعال</option><option value="error">دارای خطا</option></select>
            <button class="btn" data-mcc="reload" data-view="bots">اعمال</button>
            <span class="note" id="mccBotCount">—</span>
          </div>
          <div class="table-wrap">
            <table><thead><tr><th>ربات</th><th>وضعیت</th><th>توکن</th><th>عضویت</th><th>خطا</th><th>آخرین بررسی</th><th>اقدام</th></tr></thead><tbody id="mccBotBody"></tbody></table>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-groups">
        <div class="pane-head"><div><h2>فهرست گروه‌ها</h2><p>گروه‌های همکاری، ربات‌های عضو و ناقص، گزارش مشترکین و بررسی دستی. این گروه‌ها فقط در جدول همکاری می‌مانند و به فهرست مقصدهای مشتری نمی‌روند.</p></div></div>
        <div class="panel">
          <div class="toolbar">
            <input type="search" id="mccGroupSearch" placeholder="جستجوی عنوان یا شناسهٔ گروه…" aria-label="جستجوی گروه">
            <select id="mccGroupStatus" aria-label="وضعیت گروه"><option value="all">همهٔ وضعیت‌ها</option><option value="waiting">در انتظار</option><option value="assigned">تخصیص‌یافته</option><option value="in_progress">در حال انجام</option><option value="completed">تکمیل‌شده</option><option value="needs_review">نیازمند بررسی</option><option value="disabled">غیرفعال</option></select>
            <select id="mccGroupOnly" aria-label="فیلتر"><option value="all">همه</option><option value="problem">ناقص</option><option value="complete">کامل</option><option value="report">دارای گزارش باز</option><option value="unassignable">بدون راه ورود</option></select>
            <select id="mccGroupScope" aria-label="دامنه"><option value="all">همهٔ گروه‌ها</option><option value="invite">فقط دارای لینک دعوت</option></select>
            <button class="btn" data-mcc="reload" data-view="groups">اعمال</button>
            <span class="note" id="mccGroupCount">—</span>
          </div>
          <div class="table-wrap">
            <table><thead><tr><th>گروه</th><th>وضعیت</th><th>دسترسی</th><th>ربات‌ها</th><th>ناقص</th><th>گزارش</th><th>همکار</th><th>اقدام</th></tr></thead><tbody id="mccGroupBody"></tbody></table>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>گروه تازه</b></div>
          <div class="body">
            <p class="note">هر خط یک گروه: <span class="mono">نام | شناسه یا @username | لینک دعوت</span>. هیچ تماس تلگرامی زده نمی‌شود؛ فقط ردیف در جدول همکاری ذخیره می‌شود.</p>
            <textarea id="mccGroupImport" rows="4" placeholder="گروه نمونه | -1001234567890 | https://t.me/+abcd" style="width:100%"></textarea>
            <div class="toolbar"><button class="btn" data-mcc="group-add">افزودن گروه‌ها</button><span class="note" id="mccGroupAddMsg"></span></div>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-matrix">
        <div class="pane-head"><div><h2>ماتریس عضویت</h2><p>یک سطر برای هر گروه و یک ستون برای هر ربات فعال. خانه‌ای که هرگز بررسی نشده «بررسی‌نشده» است، نه تأییدشده.</p></div></div>
        <div class="panel">
          <div class="toolbar">
            <input type="search" id="mccMatrixSearch" placeholder="جستجوی گروه…" aria-label="جستجوی ماتریس">
            <select id="mccMatrixOnly" aria-label="فیلتر خانه"><option value="all">همه</option><option value="problem">دارای خانهٔ تأییدنشده</option><option value="verified">تأییدشده</option><option value="missing">تأییدنشده</option><option value="unknown">نامشخص</option><option value="bot_removed">ربات حذف‌شده</option><option value="unaddable">غیرقابل‌افزودن</option><option value="needs_review">نیازمند بررسی</option></select>
            <select id="mccMatrixScope" aria-label="دامنه"><option value="all">همهٔ گروه‌ها</option><option value="invite">فقط دارای لینک دعوت</option></select>
            <button class="btn" data-mcc="reload" data-view="matrix">اعمال</button>
            <span class="note" id="mccMatrixCount">—</span>
          </div>
          <div class="table-wrap">
            <table><thead id="mccMatrixHead"></thead><tbody id="mccMatrixBody"></tbody></table>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-tasks">
        <div class="pane-head"><div><h2>مرکز تخصیص</h2><p>مأموریت‌های واقعی همکاران: آزادسازی، تخصیص مجدد، تأیید و رد. هر اقدام در دفتر ممیزی ثبت می‌شود.</p></div></div>
        <div class="panel">
          <div class="toolbar">
            <input type="search" id="mccTaskSearch" placeholder="جستجوی گروه، همکار یا شناسه…" aria-label="جستجوی مأموریت">
            <select id="mccTaskStatus" aria-label="وضعیت مأموریت"><option value="active">فعال</option><option value="completed">تکمیل‌شده</option><option value="expired">منقضی</option><option value="needs_review">نیازمند بررسی</option><option value="failed">ناموفق</option><option value="cancelled">آزادشده</option><option value="all">همه</option></select>
            <button class="btn" data-mcc="reload" data-view="tasks">اعمال</button>
            <span class="note" id="mccTaskCount">—</span>
          </div>
          <div class="table-wrap">
            <table><thead><tr><th>#</th><th>گروه</th><th>همکار</th><th>وضعیت</th><th>ربات‌ها</th><th>زمان</th><th>خطا</th><th>اقدام</th></tr></thead><tbody id="mccTaskBody"></tbody></table>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>سابقهٔ همکار</b><span class="note">شناسهٔ عددی همکار را وارد کن</span></div>
          <div class="body">
            <div class="form">
              <div class="field"><label>شناسهٔ همکار</label><input type="number" id="mccHelperId" min="1"></div>
              <button class="btn" data-mcc="helper-load">نمایش سابقه</button>
            </div>
            <div class="hint" id="mccHelperPanel">هنوز همکاری انتخاب نشده است.</div>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-analytics">
        <div class="pane-head">
          <div><h2>تحلیل همکاری</h2><p>گروه‌های تکمیل‌شده، ربات‌های اضافه‌شده، نرخ موفقیت، میانگین زمان تکمیل، گزارش‌های اشتباه و مأموریت‌های رهاشده.</p></div>
          <button class="btn" data-mcc="reload" data-view="analytics">تازه‌سازی</button>
        </div>
        <div class="grid kpis" id="mccAnalyticsKpis"></div>
        <div class="panel">
          <div class="head"><b>همکاران</b></div>
          <div class="table-wrap">
            <table><thead><tr><th>همکار</th><th>وضعیت</th><th>تکمیل</th><th>رد</th><th>آخرین فعالیت</th></tr></thead><tbody id="mccAnalyticsBody"></tbody></table>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-control">
        <div class="pane-head">
          <div><h2>کنترل و هوش</h2><p>بررسی سلامت خواندنی، هم‌ترازی وضعیت با ماتریس، دسته‌بندی خطاها، تخصیص خودکار، توقف فوری و ممیزی. هیچ اکشنی پیام به تلگرام نمی‌فرستد و هیچ گروهی را تغییر نمی‌دهد.</p></div>
          <button class="btn" data-mcc="reload" data-view="control">تازه‌سازی</button>
        </div>
        <div class="grid kpis" id="mccControlKpis"></div>
        <div class="panel">
          <div class="head"><b>اقدام‌ها</b><span class="note" id="mccControlMsg">آماده</span></div>
          <div class="body">
            <div class="form">
              <div class="field"><label><input type="checkbox" id="mccControlDryRun"> حالت آزمایشی (Dry Run)</label></div>
              <button class="btn primary" data-mcc="health-scan">اجرای بررسی سلامت</button>
              <button class="btn" data-mcc="reconcile">هم‌ترازی با ماتریس</button>
              <button class="btn" data-mcc="recovery-apply">دسته‌بندی و اقدام خطاها</button>
              <button class="btn" data-mcc="assign-due">تخصیص خودکار آزادها</button>
              <button class="btn danger" data-mcc="emergency-stop">توقف فوری</button>
            </div>
            <div class="hint">حالت آزمایشی فقط برنامه را نشان می‌دهد و هیچ سطری نمی‌نویسد. بررسی سلامت از ۱۵ گروه × ربات‌های موجود با فاصلهٔ زمانی می‌خواند و Flood Wait را کامل رعایت می‌کند.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>کلیدها</b><span class="note">تغییر هر کلید در ممیزی ثبت می‌شود</span></div>
          <div class="table-wrap">
            <table><thead><tr><th>کلید</th><th>مقدار</th><th>اقدام</th></tr></thead><tbody id="mccSwitchBody"></tbody></table>
          </div>
        </div>
        <div class="split">
          <div class="panel">
            <div class="head"><b>رتبه‌بندی همکاران</b></div>
            <div class="table-wrap">
              <table><thead><tr><th>همکار</th><th>امتیاز</th><th>سطح</th><th>تکمیل</th><th>رد</th><th>نرخ موفقیت</th></tr></thead><tbody id="mccReputationBody"></tbody></table>
            </div>
          </div>
          <div class="panel">
            <div class="head"><b>خطاهای دسته‌بندی‌شده</b></div>
            <div class="table-wrap">
              <table><thead><tr><th>دسته</th><th>تعداد</th><th>اقدام</th></tr></thead><tbody id="mccCategoryBody"></tbody></table>
            </div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>اتصال به مشتری‌ها و فوروارد</b><span class="note">فقط خواندنی</span></div>
          <div class="body"><div id="mccIntegrationBody" class="grid kpis"></div>
            <div class="hint">گروه‌های همکاری هرگز وارد سهمیهٔ مشتری نمی‌شوند؛ توقف همکاری و مکث فوروارد دو کلید جدا هستند.</div>
          </div>
        </div>
        <div class="panel">
          <div class="head"><b>ممیزی عضویت</b><span class="note">who / when / what</span></div>
          <div class="table-wrap">
            <table><thead><tr><th>زمان</th><th>چه‌کسی</th><th>کار</th><th>موجودیت</th><th>جزئیات</th></tr></thead><tbody id="mccAuditBody"></tbody></table>
          </div>
        </div>
      </section>

      <section class="pane" id="pane-mcc-errors">
        <div class="pane-head"><div><h2>مرکز خطاها</h2><p>خطاهای بررسی عضویت، خطای سطح گروه و رویدادهای عضویت (حذف ربات، محدودیت نرخ، توکن نامعتبر) در یک فهرست.</p></div></div>
        <div class="panel">
          <div class="toolbar">
            <input type="search" id="mccErrorSearch" placeholder="جستجوی گروه، ربات یا متن خطا…" aria-label="جستجوی خطا">
            <select id="mccErrorKind" aria-label="نوع خطا"><option value="all">همه</option><option value="cell">خطای عضویت</option><option value="group">خطای گروه</option><option value="event">رویداد عضویت</option></select>
            <button class="btn" data-mcc="reload" data-view="errors">اعمال</button>
            <span class="note" id="mccErrorCount">—</span>
          </div>
          <div class="table-wrap">
            <table><thead><tr><th>زمان</th><th>نوع</th><th>گروه</th><th>ربات</th><th>وضعیت</th><th>کد</th><th>متن</th></tr></thead><tbody id="mccErrorBody"></tbody></table>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>
<div class="toasts" id="toasts" aria-live="polite"></div>
<script>
const S={data:null,busy:false,pane:'overview',subbot:null,route:null,mcc:null};
const $=(s)=>document.querySelector(s);
const $$=(s)=>Array.from(document.querySelectorAll(s));
const TONE={authorized:'ok',active:'ok',connected:'ok',ok:'ok',verified:'ok',published:'ok',
  flood_wait:'warn',unknown:'muted',unverified:'warn',needs_review:'warn',missing_bot:'warn',
  error:'bad',banned:'bad',deactivated:'bad',auth_key_unregistered:'bad',unauthorized:'bad',
  disabled:'muted',suspended:'bad',paused:'warn'};

function esc(v){
  return String(v===null||v===undefined?'':v).replace(/[&<>"']/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}
function attr(v){return esc(v);}
function num(v){return Number(v||0).toLocaleString('fa-IR');}
function safeUrl(v){
  const s=String(v||'');
  if(s.indexOf('http://')===0||s.indexOf('https://')===0) return s;
  if(s.indexOf('t.me/')===0) return 'https://'+s;
  return '';
}
function timeText(v){return String(v||'').replace('T',' ').slice(0,19)||'—';}
function baseName(v){
  const s=String(v||'');
  const cut=Math.max(s.lastIndexOf('/'),s.lastIndexOf(String.fromCharCode(92)));
  return cut>=0?s.slice(cut+1):s;
}
const STATUS_ICON={active:'/assets/active.png',bot_not_member:'/assets/bot_not_member.png',
  flood:'/assets/floodwait.png',flood_wait:'/assets/floodwait.png',
  permission:'/assets/permission_denied.png',needs_review:'/assets/needs_review.png'};
// The console keeps no label table of its own: the server sends the Persian
// labels with every payload (see mpp/fa_labels.py), so no screen can disagree
// with another.
function labelMap(kind){
  const labels=(S.data&&S.data.labels)||{};
  return labels[kind]||{};
}
function faStatus(v){
  const k=String(v||'').toLowerCase();
  return labelMap('status')[k]||String(v||'—');
}
function faPlatform(v){
  const k=String(v||'').toLowerCase();
  return labelMap('platform')[k]||String(v||'—');
}
function statusBadge(v,label){
  const key=String(v||'unknown');
  const tone=TONE[key]||'muted';
  const icon=STATUS_ICON[key];
  const text=label||faStatus(key);
  return '<span class="badge '+tone+'">'+(icon?'<img class="bico" src="'+icon+'" alt="">':'')+esc(text)+'</span>';
}
function badge(tone,text){return '<span class="badge '+tone+'">'+esc(text)+'</span>';}
function emptyRow(n){return '<tr><td colspan="'+n+'" class="empty">داده‌ای برای نمایش نیست.</td></tr>';}
function kindFa(k){
  return labelMap('kind')[String(k||'').toLowerCase()]||k||'—';
}
function rows(list){return Array.isArray(list)?list:[];}
function toast(msg,tone){
  const box=document.getElementById('toasts'); if(!box) return;
  const el=document.createElement('div');
  el.className='toast '+(tone||'ok');
  el.textContent=String(msg||'');
  box.appendChild(el);
  setTimeout(function(){el.remove();},4200);
}
async function api(path){
  const r=await fetch(path,{credentials:'same-origin',headers:{'Accept':'application/json'}});
  if(!r.ok) throw new Error('HTTP '+r.status);
  return r.json();
}
async function post(path,body){
  const r=await fetch(path,{
    method:'POST',credentials:'same-origin',
    headers:{'Content-Type':'application/json','Accept':'application/json'},
    body:JSON.stringify(body||{})
  });
  let data={};
  try{data=await r.json();}catch(e){data={};}
  if(!r.ok) throw new Error(data.error||('HTTP '+r.status));
  if(data && data.ok===false) throw new Error(data.error||'operation failed');
  return data;
}
function sleep(ms){return new Promise(function(res){setTimeout(res,ms);});}
async function runTask(path,body){
  const started=await post(path,body);
  if(!started.task) return started;
  for(let i=0;i<120;i++){
    await sleep(1000);
    const rec=await api('/api/task?id='+encodeURIComponent(started.task));
    if(rec.state==='done') return rec.result;
    if(rec.state==='error') throw new Error(rec.error||'task failed');
  }
  throw new Error('زمان اجرای عملیات به پایان رسید');
}
async function guard(btn,fn){
  if(btn) btn.disabled=true;
  try{await fn();}
  catch(err){toast((err&&err.message)?err.message:String(err),'bad');}
  finally{if(btn) btn.disabled=false;}
}

const PANE_TITLES={
  overview:'داشبورد عملیاتی',ai:'دستیار هوشمند و رفع خطا',bots:'مدیریت ربات‌ها',
  credentials:'اعتبارنامه‌های API',tunnels:'تنظیمات و شبکه',
  sessions:'حساب‌های تلگرام',customers:'مدیریت مشتریان',plans:'پلن‌ها و تعرفه',
  groups:'کانال‌ها و گروه‌ها',queue:'صف عملیات',review:'گزارش خطاها',
  moderation:'مودریشن',helpers:'همکاری با ما',chains:'زمان‌بندی و زنجیره ارسال',
  quota:'اعتبار و سهمیه',links:'لینک‌ها و عضویت',gaps:'گسست‌های پیام',
  metrics:'متریک‌ها',audit:'گزارش‌ها و تاریخچه',subbots:'ربات‌های مشتری',
  onboarding:'جذب مشترک',routes:'مدیریت فوروارد',
  mcc:'داشبورد عضویت',"mcc-bots":'فهرست ربات‌ها',"mcc-groups":'فهرست گروه‌ها',
  "mcc-matrix":'ماتریس عضویت',"mcc-tasks":'مرکز تخصیص',
  "mcc-analytics":'تحلیل همکاری',"mcc-errors":'مرکز خطاها',
  "mcc-control":'کنترل و هوش'
};
function showPane(name){
  if(!PANE_TITLES[name]) name='overview';
  S.pane=name;
  $$('.pane').forEach(function(p){p.classList.toggle('active',p.id==='pane-'+name);});
  const leaf=document.querySelector('.nav button[data-pane="'+name+'"]');
  $$('.nav button[data-pane]').forEach(function(b){b.classList.toggle('active',b.dataset.pane===name);});
  const group=leaf?leaf.closest('.sub'):null;
  $$('.nav .sub').forEach(function(s){s.classList.toggle('open',s===group);});
  $$('.nav button.grp').forEach(function(g){
    g.classList.toggle('active',!!group&&g.dataset.group===group.dataset.group);
  });
  const title=document.getElementById('pageTitle');
  if(title) title.textContent=PANE_TITLES[name];
  const subtitle=document.getElementById('pageSub');
  if(subtitle) subtitle.textContent=(leaf&&leaf.dataset.sub)||'';
  const box=document.getElementById('content');
  if(box) box.scrollTop=0;
  if(window.location.hash!=='#'+name) history.replaceState(null,'','#'+name);
  if(name.indexOf('mcc')===0) loadMcc(name);
}

function fillSelect(id,items,valueKey,labelKey,emptyLabel){
  const el=document.getElementById(id); if(!el) return;
  const current=el.value;
  let html='';
  if(emptyLabel!==null) html+='<option value="">'+esc(emptyLabel)+'</option>';
  html+=rows(items).map(function(item){
    return '<option value="'+attr(item[valueKey])+'">'+esc(item[labelKey])+'</option>';
  }).join('');
  el.innerHTML=html;
  if(current) el.value=current;
}
function showBotAdmins(){
  const sel=document.getElementById('botAdminBot');
  const out=document.getElementById('botAdminMsg');
  if(!sel||!out) return;
  const bot=rows((S.data||{}).bots).filter(function(b){return String(b.id)===String(sel.value);})[0];
  if(!bot){out.textContent='یک ربات انتخاب کن تا مدیرانش را ببینی.';return;}
  const ids=bot.admin_ids||[];
  out.textContent='مدیران اضافه‌شدهٔ «'+(bot.label||('#'+bot.id))+'»: '+(ids.length?ids.join('، '):'هنوز کسی اضافه نشده')+' — شناسهٔ عددی خودت را اضافه کن تا منوی ربات را ببینی.';
}

document.addEventListener('change',function(e){
  if(e.target&&e.target.id==='botAdminBot') showBotAdmins();
});

function fillCustomerSelects(d){
  ['quotaCustomer','quotaCustomer2','groupCustomer','chainCustomer',
   'onbCustomer','onbConsentCustomer','onbBotCustomer','routeCustomer'].forEach(function(id){
    fillSelect(id,d.customers,'customer_id','name','انتخاب مشتری…');
  });
  fillSelect('botAdminBot',d.bots,'id','label','انتخاب ربات…');
  fillSelect('destImportBot',d.bots,'id','label','ربات مدیر (خودکار)');
  showBotAdmins();
}

async function refresh(){
  if(S.busy) return;
  S.busy=true;
  const dot=document.getElementById('liveDot');
  try{
    S.data=await api('/api/console');
    renderAll();
    if((S.pane||'').indexOf('mcc')===0) loadMcc(S.pane);
    if(dot) dot.className='dot';
    const stamp=document.getElementById('lastUpdate');
    if(stamp) stamp.textContent='آخرین به‌روزرسانی: '+new Date().toLocaleTimeString('fa-IR');
  }catch(err){
    if(dot) dot.className='dot bad';
    toast('دریافت داده ناموفق: '+(err&&err.message?err.message:err),'bad');
  }finally{S.busy=false;}
}

function renderAll(){
  const d=S.data||{};
  renderChrome(d);
  renderOverview(d);
  renderAi(d);
  renderBots(d);
  renderCredentials(d);
  renderTunnels(d);
  renderSessions(d);
  renderCustomers(d);
  renderPlans(d);
  renderGroups(d);
  renderQueue(d);
  renderReview(d);
  renderModeration(d);
  renderHelpers(d);
  renderChains(d);
  renderQuota(d);
  renderLinks(d);
  renderGaps(d);
  renderMetrics(d);
  renderAudit(d);
  renderSubBots(d);
  renderOnboarding(d);
  renderRoutes(d);
  fillCustomerSelects(d);
  fillSelect('sessionCredential',d.api_credentials,'id','label','انتخاب اعتبارنامه…');
  fillSelect('sessionCredential2',d.api_credentials,'id','label','بدون تغییر');
  const tunnelOptions=rows(d.tunnels).map(function(t){return {id:t.id,label:t.name+' ('+t.protocol+')'};});
  fillSelect('sessionTunnel',tunnelOptions,'id','label','بدون تونل (سراسری)');
  fillSelect('sessionTunnel2',tunnelOptions,'id','label','بدون تغییر');
  fillSelect('sessionAccount',d.sessions,'id','label','انتخاب سشن…');
}

function renderChrome(d){
  applyBranding(d.preferences||{});
  const st=d.status||{};
  const tunnel=d.tunnel||{};
  const mode=document.getElementById('modeChip');
  if(mode){
    mode.textContent=(st.mode||'—')+' | '+(st.live_send_enabled?'ارسال واقعی':'ایمن');
    mode.className='chip '+(st.live_send_enabled?'warn':'ok');
  }
  const tchip=document.getElementById('tunnelChip');
  if(tchip){
    tchip.textContent='تونل: '+(tunnel.listener_ready?'متصل':'قطع');
    tchip.className='chip '+(tunnel.listener_ready?'ok':'bad');
  }
  const navQueue=document.getElementById('navQueueCount');
  if(navQueue) navQueue.textContent=num((st.queue||{}).pending||0);
  const navReview=document.getElementById('navReviewCount');
  if(navReview) navReview.textContent=num(rows(d.review).length);
  const stop=document.getElementById('stopBtn');
  const stopLabel=document.getElementById('stopLabel');
  if(stopLabel) stopLabel.textContent=st.global_stop?'ادامه ارسال':'توقف اضطراری';
  if(stop) stop.className='btn '+(st.global_stop?'primary':'danger');
  const sideMode=document.getElementById('sideMode');
  if(sideMode) sideMode.textContent=st.mode||'—';
  const sideKey=document.getElementById('sideKey');
  if(sideKey) sideKey.textContent=st.key_source||'—';
  const sidePy=document.getElementById('sidePy');
  if(sidePy) sidePy.textContent=st.python||'—';
}

// Owner branding: names, tagline and every navigation label are editable in
// desktop → ظاهر و برندینگ (ui_preferences.section_labels).
function applyBranding(prefs){
  const name=document.getElementById('brandName');
  if(name) name.textContent=prefs.brand_name||'MPP v3';
  const tagline=document.getElementById('brandTagline');
  if(tagline) tagline.textContent=prefs.brand_tagline||'OPS CONSOLE';
  if(prefs.app_title) document.title=prefs.app_title;
  const labels=prefs.section_labels||{};
  document.querySelectorAll('#nav button[data-pane]').forEach(function(btn){
    const span=btn.querySelector('span');
    if(!span) return;
    if(!btn.dataset.defaultLabel) btn.dataset.defaultLabel=span.textContent;
    const key=btn.getAttribute('data-pane');
    span.textContent=labels[key]||btn.dataset.defaultLabel;
  });
}

function renderOverview(d){
  const st=d.status||{};
  const q=st.queue||{};
  const sessions=rows(d.sessions);
  const cards=[
    ['مشتریان',num(rows(d.customers).length),'ok'],
    ['ربات‌های فعال',num(rows(d.bots).filter(function(b){return b.enabled;}).length),'ok'],
    ['سشن‌های سالم',num(sessions.filter(function(s){return s.status==='authorized';}).length),'ok'],
    ['تونل‌های ثبت‌شده',num(rows(d.tunnels).length),'purple'],
    ['در صف',num(q.pending),'warn'],
    ['بازبینی',num(rows(d.review).length),'bad']
  ];
  const kpis=document.getElementById('overviewKpis');
  if(kpis) kpis.innerHTML=cards.map(function(c){
    return '<div class="kpi '+c[2]+'"><span>'+esc(c[0])+'</span><b>'+esc(c[1])+'</b></div>';
  }).join('');
  const queueStrip=document.getElementById('overviewQueueKpis');
  if(queueStrip){
    const states=[
      ['در انتظار ارسال',q.pending,'warn'],
      ['در حال ارسال',q.publishing,'purple'],
      ['نیازمند بازبینی',q.needs_manager_review,'bad'],
      ['نتیجه نامشخص',q.unknown_result,'bad'],
      ['منتظر پنجره',q.held_by_window,'muted'],
      ['منقضی',q.expired_in_review,'muted']
    ];
    queueStrip.innerHTML=states.map(function(s){
      return '<div class="kpi '+s[2]+'"><span>'+esc(s[0])+'</span><b>'+esc(num(s[1]||0))+'</b></div>';
    }).join('');
  }
  const sys=document.getElementById('systemKv');
  if(sys){
    const items=[
      ['حالت',st.mode||'—'],['پنجره',st.window||'—'],
      ['توقف سراسری',st.global_stop?'فعال':'غیرفعال'],
      ['ارسال واقعی',st.live_send_enabled?'تأییدشده':'غیرفعال'],
      ['لیسنر تونل',(d.tunnel||{}).listener||'—'],
      ['صف در حال ارسال',q.publishing||0]
    ];
    sys.innerHTML=items.map(function(it){
      return '<div><span>'+esc(it[0])+'</span><b>'+esc(it[1])+'</b></div>';
    }).join('');
  }
  const stream=document.getElementById('liveStream');
  if(stream){
    const deliveries=rows(d.deliveries).slice(0,40);
    stream.innerHTML=deliveries.length?deliveries.map(function(r){
      const tone=r.status==='published'?'ok':(r.status==='failed'?'bad':'warn');
      return '<div class="'+tone+'">#'+attr(r.id)+' '+esc(faStatus(r.status))+' · '+esc(r.destination)+' · '+esc(r.message)+'</div>';
    }).join(''):'<div>رویدادی ثبت نشده است.</div>';
  }
  const count=document.getElementById('streamCount');
  if(count) count.textContent=num(rows(d.deliveries).length)+' رکورد';
}

function renderBots(d){
  const body=document.getElementById('botsBody'); if(!body) return;
  const items=rows(d.bots);
  body.innerHTML=items.length?items.map(function(b){
    return '<tr><td>'+num(b.id)+'</td>'+
      '<td><b>'+esc(b.label||'—')+'</b><span class="sub">'+esc(b.username?'@'+b.username:'no username')+'</span></td>'+
      '<td>'+statusBadge(b.status)+'</td>'+
      '<td>'+(b.enabled?badge('ok','فعال'):badge('muted','غیرفعال'))+'</td>'+
      '<td>'+(b.has_token?badge('ok','ذخیره‌شده'):badge('bad','ندارد'))+'</td>'+
      '<td>'+num(b.destinations)+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-act="bot-admins" data-id="'+attr(b.id)+'">مدیران'+(b.admin_ids&&b.admin_ids.length?' ('+num(b.admin_ids.length)+')':'')+'</button>'+
        '<button class="btn sm" data-act="bot-verify" data-id="'+attr(b.id)+'">بررسی</button>'+
        '<button class="btn sm" data-act="bot-toggle" data-id="'+attr(b.id)+'" data-enabled="'+(b.enabled?'0':'1')+'">'+(b.enabled?'غیرفعال':'فعال')+'</button>'+
        '<button class="btn sm danger" data-act="bot-remove" data-id="'+attr(b.id)+'">حذف</button>'+
      '</td></tr>';
  }).join(''):emptyRow(7);
  const c=document.getElementById('botsCount');
  if(c) c.textContent=num(items.length)+' ربات';
}

function renderCredentials(d){
  const body=document.getElementById('credBody'); if(!body) return;
  const items=rows(d.api_credentials);
  body.innerHTML=items.length?items.map(function(c){
    return '<tr><td>'+num(c.id)+'</td><td>'+esc(c.label)+'</td>'+
      '<td class="mono">'+esc(c.api_id)+'</td>'+
      '<td class="mono">'+esc(c.hash||'••••••••')+'</td>'+
      '<td>'+(c.enabled?badge('ok','فعال'):badge('muted','غیرفعال'))+'</td>'+
      '<td class="actions"><button class="btn sm danger" data-act="cred-remove" data-id="'+attr(c.id)+'">حذف</button></td></tr>';
  }).join(''):emptyRow(6);
}

function renderTunnels(d){
  const items=rows(d.tunnels);
  const coreState=document.getElementById('tunnelCoreState');
  if(coreState){
    const core=(d.tunnel||{});
    coreState.textContent=core.core_found?('نصب‌شده: '+(core.core||'xray')):'نصب نشده';
    coreState.className='note '+(core.core_found?'ok':'warn');
  }
  const body=document.getElementById('tunnelBody');
  if(body){
    body.innerHTML=items.length?items.map(function(t){
      const active=!!t.is_active;
      return '<tr'+(active?' class="row-active"':'')+'><td>'+num(t.id)+'</td>'+
        '<td><b>'+esc(t.name)+'</b>'+(active?' '+badge('ok','فعال — همین پروفایل در «اتصال» استفاده می‌شود'):'')+'</td><td>'+esc(t.protocol)+'</td>'+
        '<td class="mono">'+esc((t.server_host||'—')+':'+(t.server_port||'—'))+'</td>'+
        '<td>'+statusBadge(t.last_status)+'</td><td class="mono">'+esc((t.last_ping_ms===null||t.last_ping_ms===undefined)?'—':t.last_ping_ms+'ms')+'</td>'+
        '<td class="actions">'+
          (active?'':'<button class="btn sm primary" data-act="tunnel-select" data-id="'+attr(t.id)+'">فعال‌سازی</button>')+
          '<button class="btn sm" data-act="tunnel-connect">اتصال</button>'+
          '<button class="btn sm" data-act="tunnel-test">آزمون</button>'+
          '<button class="btn sm" data-act="tunnel-disconnect">قطع</button>'+
          '<button class="btn sm danger" data-act="tunnel-remove" data-id="'+attr(t.id)+'">حذف</button>'+
        '</td></tr>';
    }).join(''):emptyRow(7);
  }
  const kpis=document.getElementById('tunnelKpis');
  if(kpis){
    const active=d.active_tunnel||{};
    const tunnel=d.tunnel||{};
    const cards=[
      ['پروفایل فعال',active.name||'—','purple'],
      ['لیسنر',(tunnel.listener||'—')+' '+(tunnel.listener_ready?'✔':'✕'),tunnel.listener_ready?'ok':'bad'],
      ['هسته',tunnel.core_found?'موجود':'یافت نشد',tunnel.core_found?'ok':'warn'],
      ['پینگ',(tunnel.ping_ms===null||tunnel.ping_ms===undefined)?'—':tunnel.ping_ms+'ms','ok']
    ];
    kpis.innerHTML=cards.map(function(c){
      return '<div class="kpi '+c[2]+'"><span>'+esc(c[0])+'</span><b>'+esc(c[1])+'</b></div>';
    }).join('');
  }
  const guide=document.getElementById('tunnelGuide');
  if(guide){
    const tunnel=d.tunnel||{};
    const lines=[];
    lines.push('<div><span>لیسنر SOCKS5</span><b>'+esc(tunnel.listener||'—')+' '+(tunnel.socks_ready?'✔':'✕')+'</b></div>');
    lines.push('<div><span>لیسنر HTTP'+(tunnel.http_required?' (لازم)':' (اختیاری)')+'</span><b>'+esc(tunnel.http_listener||'—')+' '+(tunnel.http_ready?'✔':'✕')+'</b></div>');
    lines.push('<div><span>هستهٔ پروژه (xray/sing-box)</span><b>'+(tunnel.core_found?'موجود':'یافت نشد')+'</b></div>');
    lines.push('<div><span>آماده برای تلگرام</span><b>'+(tunnel.telegram_ready?'بله':'نه')+'</b></div>');
    (tunnel.guidance||[]).forEach(function(line){
      lines.push('<div class="note">'+esc(line)+'</div>');
    });
    if(tunnel.core_expected&&tunnel.core_expected.length){
      lines.push('<div class="note mono">'+esc(tunnel.core_expected.join('  |  '))+'</div>');
    }
    guide.innerHTML=lines.join('');
  }
}

function renderSessions(d){
  const body=document.getElementById('sessionBody'); if(!body) return;
  const items=rows(d.sessions);
  body.innerHTML=items.length?items.map(function(s){
    return '<tr><td>'+num(s.id)+'</td>'+
      '<td><b>'+esc(s.label)+'</b><span class="sub">'+esc(s.phone_masked||'')+'</span></td>'+
      '<td>'+esc(s.credential||'—')+'</td><td>'+esc(s.tunnel||'سراسری')+'</td>'+
      '<td>'+statusBadge(s.status)+'</td>'+
      '<td>'+(s.session_exists?badge('ok','موجود'):badge('muted','ساخته نشده'))+'<span class="sub">'+esc(baseName(s.session_file))+'</span></td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-act="session-check" data-id="'+attr(s.id)+'">بررسی زنده</button>'+
        '<button class="btn sm" data-act="session-toggle" data-id="'+attr(s.id)+'" data-enabled="'+(s.enabled?'0':'1')+'">'+(s.enabled?'غیرفعال':'فعال')+'</button>'+
        '<button class="btn sm danger" data-act="session-logout" data-id="'+attr(s.id)+'">خروج</button>'+
      '</td></tr>';
  }).join(''):emptyRow(7);
}

function renderCustomers(d){
  const body=document.getElementById('customerBody'); if(!body) return;
  const items=rows(d.customers);
  body.innerHTML=items.length?items.map(function(c){
    const sub=[c.telegram_username?('@'+c.telegram_username):'',c.phone_number||''].filter(Boolean).join(' · ');
    return '<tr><td><b>'+esc(c.name||'مشتری بدون نام')+'</b><span class="sub sub-fa">'+esc(sub||c.code||'')+'</span></td>'+
      '<td>'+statusBadge(c.subscription_status,c.subscription_status_fa)+'</td>'+
      '<td>'+esc(c.plan_name||c.plan_code||'بدون پلن')+'</td>'+
      '<td class="mono">'+num(c.credit_balance)+'</td>'+
      '<td class="mono">'+num(c.selected_groups)+'/'+esc(c.max_destinations||'∞')+'</td>'+
      '<td class="mono">'+num(c.daily_sent_count)+'/'+esc(c.daily_quota||'∞')+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-act="customer-credit" data-id="'+attr(c.customer_id)+'">اعتبار</button>'+
        '<button class="btn sm" data-act="customer-rename" data-id="'+attr(c.customer_id)+'" data-name="'+attr(c.name||'')+'">نام</button>'+
        '<button class="btn sm" data-act="customer-status" data-id="'+attr(c.customer_id)+'" data-status="'+attr(c.subscription_status)+'">'+(c.subscription_status==='active'?'تعلیق':'فعال')+'</button>'+
        '<button class="btn sm" data-act="customer-plan" data-id="'+attr(c.customer_id)+'" data-plan="'+attr(c.plan_code||'')+'">پلن</button>'+
        '<button class="btn sm" data-act="customer-extend" data-id="'+attr(c.customer_id)+'">تمدید</button>'+
        '<button class="btn sm" data-act="customer-daily" data-id="'+attr(c.customer_id)+'">سهمیه روز</button>'+
      '</td></tr>';
  }).join(''):emptyRow(7);
  const c=document.getElementById('customersCount');
  if(c) c.textContent=num(items.length)+' مشتری';
}

function renderPlans(d){
  const body=document.getElementById('planBody'); if(!body) return;
  const items=rows(d.plans);
  body.innerHTML=items.length?items.map(function(p){
    return '<tr><td class="mono">'+esc(p.code)+'</td><td>'+esc(p.name)+'</td>'+
      '<td class="mono">'+esc(p.group_limit?p.group_limit:'بدون سقف')+'</td><td class="mono">'+num(p.price_toman||0)+'</td>'+
      '<td>'+(p.active?badge('ok','فعال'):badge('muted','غیرفعال'))+'</td></tr>';
  }).join(''):emptyRow(5);
}

function renderGroups(d){
  const body=document.getElementById('destBody'); if(!body) return;
  const items=rows(d.destinations);
  body.innerHTML=items.length?items.map(function(r){
    const tone={active:'ok',disabled:'muted',flood:'warn',bot_not_member:'bad',permission:'bad',review:'purple'}[r.state]||'muted';
    return '<tr><td>'+num(r.id)+'</td>'+
      '<td><b>'+esc(r.title)+'</b><span class="sub">'+esc(r.external_id)+'</span></td>'+
      '<td>'+esc(kindFa(r.kind))+'</td><td>'+badge(tone,r.state_label||faStatus(r.state))+'</td>'+
      '<td>'+esc(r.account_label||'—')+'</td><td class="mono">'+num(r.parked)+'</td>'+
      '<td class="actions"><button class="btn sm" data-act="dest-toggle" data-id="'+attr(r.id)+'" data-enabled="'+(r.enabled?'0':'1')+'">'+(r.enabled?'غیرفعال':'فعال')+'</button></td></tr>';
  }).join(''):emptyRow(7);
  const c=document.getElementById('destCount');
  if(c){
    const counts=d.destination_counts||{};
    c.textContent=num(counts.total)+' مقصد | '+num(counts.active)+' سالم | '+num(counts.bot_not_member)+' عدم عضویت';
  }
}

function renderQueue(d){
  const st=d.status||{};
  const q=st.queue||{};
  const lag=d.queue_lag||st.queue_lag||{};
  const kpis=document.getElementById('queueKpis');
  if(kpis){
    const cards=[
      ['در انتظار',num(q.pending),'warn'],
      ['در حال ارسال',num(q.publishing),'ok'],
      ['بازبینی',num(q.needs_manager_review),'purple'],
      ['نامشخص',num(q.unknown_result),'bad'],
      ['نرخ',num(lag.rate_per_min)+'/دقیقه','ok'],
      ['تخمین تخلیه',lag.eta_seconds===null||lag.eta_seconds===undefined?'—':num(lag.eta_seconds)+'s','ok']
    ];
    kpis.innerHTML=cards.map(function(c){
      return '<div class="kpi '+c[2]+'"><span>'+esc(c[0])+'</span><b>'+esc(c[1])+'</b></div>';
    }).join('');
  }
  const body=document.getElementById('deliveryBody');
  if(body){
    const items=rows(d.deliveries);
    body.innerHTML=items.length?items.map(function(r){
      const tone=r.status==='published'?'ok':(r.status==='failed'?'bad':'warn');
      return '<tr><td>'+num(r.id)+'</td><td class="mono">'+esc(r.destination)+'</td>'+
        '<td>'+badge(tone,r.status)+'</td><td class="mono">'+num(r.attempts)+'</td>'+
        '<td class="mono">'+esc(r.error_code||'—')+'</td>'+
        '<td>'+esc(r.message||'—')+'</td><td class="mono">'+esc(timeText(r.updated_at))+'</td></tr>';
    }).join(''):emptyRow(7);
  }
}

function renderReview(d){
  const body=document.getElementById('reviewBody'); if(!body) return;
  const items=rows(d.review);
  body.innerHTML=items.length?items.map(function(r){
    return '<tr><td>'+num(r.id)+'</td><td>'+esc(r.destination)+'</td>'+
      '<td>'+badge('bad',r.error_text||'—')+'</td><td>'+esc(r.message||'—')+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm primary" data-act="review" data-id="'+attr(r.id)+'" data-approve="1">تأیید</button>'+
        '<button class="btn sm danger" data-act="review" data-id="'+attr(r.id)+'" data-approve="0">رد</button>'+
      '</td></tr>';
  }).join(''):emptyRow(5);
  const c=document.getElementById('reviewCount');
  if(c) c.textContent=num(items.length)+' مرسوله';
}

function renderModeration(d){
  const rules=rows(d.moderation_rules);
  const rbody=document.getElementById('ruleBody');
  if(rbody){
    rbody.innerHTML=rules.length?rules.map(function(r){
      return '<tr><td>'+num(r.id)+'</td><td>'+esc(r.name)+'</td><td>'+esc(r.rule_type)+'</td>'+
        '<td>'+badge(r.action==='block'?'bad':'warn',r.action)+'</td>'+
        '<td>'+(r.enabled?badge('ok','فعال'):badge('muted','خاموش'))+'</td>'+
        '<td class="actions"><button class="btn sm" data-act="rule-toggle" data-id="'+attr(r.id)+'" data-enabled="'+(r.enabled?'0':'1')+'">'+(r.enabled?'خاموش':'روشن')+'</button></td></tr>';
    }).join(''):emptyRow(6);
  }
  const events=rows(d.moderation_events);
  const ebody=document.getElementById('eventBody');
  if(ebody){
    ebody.innerHTML=events.length?events.map(function(e){
      return '<tr><td>'+num(e.id)+'</td><td>'+esc(e.category)+'</td>'+
        '<td>'+badge(e.action_taken==='block'?'bad':'warn',e.action_taken)+'</td>'+
        '<td>'+esc(e.rule_triggered||'—')+'</td><td>'+esc(e.customer_id===null||e.customer_id===undefined?'—':e.customer_id)+'</td>'+
        '<td>'+(e.reviewed?badge('ok','بازبینی‌شده'):badge('warn','باز' ))+'</td>'+
        '<td class="actions">'+(e.reviewed?'':'<button class="btn sm" data-act="event-review" data-id="'+attr(e.id)+'">علامت‌گذاری</button>')+'</td></tr>';
    }).join(''):emptyRow(7);
  }
}

function renderHelpers(d){
  const body=document.getElementById('helperBody');
  if(body){
    const items=rows(d.helpers);
    body.innerHTML=items.length?items.map(function(h){
      return '<tr><td>'+num(h.id)+'</td><td class="mono">'+esc(h.telegram_user_id)+'</td>'+
        '<td>'+esc(h.username||'—')+'</td><td>'+statusBadge(h.status)+'</td>'+
        '<td class="mono">'+num(h.completed_tasks_count)+'</td><td class="mono">'+num(h.active_batch_number)+'</td>'+
        '<td class="actions"><button class="btn sm" data-act="helper-assign" data-id="'+attr(h.id)+'">تخصیص دسته</button></td></tr>';
    }).join(''):emptyRow(7);
  }
  const tasks=document.getElementById('helperTaskBody');
  if(tasks){
    const items=rows(d.helper_tasks);
    tasks.innerHTML=items.length?items.map(function(t){
      return '<tr><td>'+num(t.id)+'</td><td>'+esc(t.helper)+'</td><td>'+esc(t.destination)+'</td>'+
        '<td>'+statusBadge(t.status)+'</td><td>'+esc(t.last_error||'—')+'</td></tr>';
    }).join(''):emptyRow(5);
  }
}

function renderChains(d){
  const body=document.getElementById('chainBody'); if(!body) return;
  const items=rows(d.chains);
  body.innerHTML=items.length?items.map(function(c){
    return '<tr><td>'+num(c.id)+'</td><td class="mono">'+esc(c.customer_id)+'</td><td>'+esc(c.name)+'</td>'+
      '<td class="mono">'+num(c.interval_minutes)+'m</td><td class="mono">'+num(c.messages)+'</td>'+
      '<td class="mono">'+num(c.repetitions_completed)+'/'+esc(c.max_repetitions===null||c.max_repetitions===undefined?'∞':c.max_repetitions)+'</td>'+
      '<td>'+(c.enabled?badge('ok','فعال'):badge('muted','متوقف'))+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-act="chain-message" data-id="'+attr(c.id)+'">افزودن پیام</button>'+
        '<button class="btn sm primary" data-act="chain-run" data-id="'+attr(c.id)+'">اجرای چرخه</button>'+
      '</td></tr>';
  }).join(''):emptyRow(8);
}

function renderQuota(d){
  const body=document.getElementById('quotaBody'); if(!body) return;
  const items=rows(d.customers);
  body.innerHTML=items.length?items.map(function(c){
    return '<tr><td><b>'+esc(c.name||'مشتری بدون نام')+'</b></td><td class="mono">'+num(c.credit_balance)+'</td>'+
      '<td class="mono">'+num(c.total_sent_count)+'</td>'+
      '<td class="mono">'+esc(c.daily_quota||'∞')+'</td><td class="mono">'+num(c.daily_sent_count)+'</td></tr>';
  }).join(''):emptyRow(5);
}

function renderLinks(d){
  const body=document.getElementById('linkBody'); if(!body) return;
  const items=rows(d.links);
  body.innerHTML=items.length?items.map(function(l){
    const url=safeUrl(l.url);
    const cell=url?'<a href="'+attr(url)+'" target="_blank" rel="noopener noreferrer">'+esc(l.url)+'</a>':esc(l.url);
    return '<tr><td>'+num(l.id)+'</td><td class="mono">'+cell+'</td>'+
      '<td>'+statusBadge(l.status)+'</td><td>'+(l.joined_by_system?badge('ok','بله'):badge('muted','خیر'))+'</td>'+
      '<td class="mono">'+esc(timeText(l.created_at))+'</td></tr>';
  }).join(''):emptyRow(5);
}

function renderGaps(d){
  const body=document.getElementById('gapBody'); if(!body) return;
  const items=rows(d.gaps);
  body.innerHTML=items.length?items.map(function(g){
    return '<tr><td>'+num(g.id)+'</td><td class="mono">'+esc(g.source_id||'—')+'</td>'+
      '<td class="mono">'+esc(g.after||'—')+'</td><td class="mono">'+esc(g.before||'—')+'</td>'+
      '<td class="mono">'+num(g.size)+'</td>'+
      '<td class="actions"><button class="btn sm danger" data-act="gap-resolve" data-id="'+attr(g.id)+'">بستن</button></td></tr>';
  }).join(''):emptyRow(6);
}

const METRIC_FA={delivery_attempts:'تلاش تحویل',delivery_published:'ارسال موفق',delivery_failed:'ارسال ناموفق',
  queue_pending:'در صف',flood_waits:'FloodWait',duplicate_media:'رسانه تکراری',ingested_messages:'پیام ورودی',
  tokens_used:'توکن مصرفی',errors:'خطاها',total:'کل'};
function renderMetrics(d){
  const metrics=d.metrics||{};
  const entries=Object.keys(metrics).filter(function(k){
    return typeof metrics[k]==='number';
  }).slice(0,12);
  const kpis=document.getElementById('metricKpis');
  if(kpis){
    kpis.innerHTML=entries.length?entries.map(function(k){
      return '<div class="kpi"><span>'+esc(METRIC_FA[k]||k)+'</span><b>'+num(metrics[k])+'</b></div>';
    }).join(''):'<div class="kpi"><span>هنوز متریکی ثبت نشده</span><b>0</b></div>';
  }
  const kv=document.getElementById('metricKv');
  if(kv){
    kv.innerHTML=entries.map(function(k){
      return '<div><span>'+esc(k)+'</span><b>'+esc(metrics[k])+'</b></div>';
    }).join('')||'<div><span>—</span><b>—</b></div>';
  }
  const rate=document.getElementById('rateKv');
  if(rate){
    const rl=(d.status||{}).rate_limit||{};
    rate.innerHTML=Object.keys(rl).map(function(k){
      return '<div><span>'+esc(k)+'</span><b>'+esc(typeof rl[k]==='object'?JSON.stringify(rl[k]):rl[k])+'</b></div>';
    }).join('')||'<div><span>—</span><b>—</b></div>';
  }
}

function renderAudit(d){
  const body=document.getElementById('auditBody'); if(!body) return;
  const items=rows(d.audit);
  body.innerHTML=items.length?items.map(function(a){
    return '<tr><td>'+num(a.id)+'</td><td class="mono">'+esc(timeText(a.created_at))+'</td>'+
      '<td>'+esc(a.actor)+'</td><td class="mono">'+esc(a.action)+'</td>'+
      '<td class="mono">'+esc(a.target)+'</td>'+
      '<td><span class="sub">'+esc(String(a.detail||'').slice(0,160))+'</span></td></tr>';
  }).join(''):emptyRow(6);
}

function onbTone(state){
  return state==='verified'?'ok':(state==='needs_attention'||state==='suspended')?'bad':state==='verifying'?'warn':'muted';
}
function renderOnboarding(d){
  const ob=d.onboarding||{};
  const body=document.getElementById('onboardingBody'); if(!body) return;
  const pol=ob.policy||{};
  const hint=document.getElementById('onbPolicyHint');
  if(hint) hint.textContent='سیاست: '+(pol.enabled?'فعال':'غیرفعال')+' | کانال: '+(pol.chat_ref||'—')+' | ربات بررسی‌کننده: #'+(pol.verifier_account_id||'—')+(pol.updated_at?(' | '+pol.updated_at.slice(0,19)):'');
  const items=Array.isArray(ob.rows)?ob.rows:[];
  const count=document.getElementById('onbCount');
  if(count) count.textContent=num(items.length)+' مشترک';
  if(!items.length){body.innerHTML='<tr><td colspan="10" class="muted">هنوز مشترکی در جریان جذب نیست.</td></tr>';return;}
  body.innerHTML=items.map(function(r){
    const s1=r.slot1||{},s2=r.slot2||{},ch=r.channel||{},consent=r.consent||{};
    const slotCell=function(s){
      return '<td>'+(s&&s.has_token?(esc(s.username||('id:'+s.bot_user_id))+' '+badge(onbTone(s.status),s.status_fa)):'<span class="muted">—</span>')+'</td>';
    };
    const err=[s1.last_error,s2.last_error,ch.error].filter(Boolean).join(' | ');
    return '<tr>'+
      '<td>'+esc(r.code||('#'+r.customer_id))+'</td>'+
      '<td class="mono">'+esc(r.telegram_user_id||'—')+'</td>'+
      slotCell(s1)+slotCell(s2)+
      '<td>'+badge(onbTone(ch.status),ch.status_fa||'—')+'</td>'+
      '<td>'+(consent.given?badge('ok','ثبت‌شده'):badge('bad','ثبت نشده'))+'</td>'+
      '<td>'+badge(onbTone(r.state),r.state_fa)+'</td>'+
      '<td class="muted">'+esc(err||'—')+'</td>'+
      '<td class="dest-cell">'+
        '<input type="text" class="onb-ref" placeholder="@group یا -100…" autocomplete="off" style="width:130px" aria-label="نشانی مقصد">'+
        '<select class="onb-slot" aria-label="اسلات ربات" style="width:58px"><option value="1">ربات ۱</option><option value="2">ربات ۲</option></select>'+
        '<button class="btn small" data-act="onb-dest" data-id="'+attr(r.customer_id)+'">بررسی دسترسی</button>'+
        '<span class="sub onb-dest-result"></span>'+
      '</td>'+
      '<td>'+
        '<button class="btn small" data-act="onb-check" data-id="'+attr(r.customer_id)+'">کانال</button>'+
        '<button class="btn small" data-act="onb-reverify1" data-id="'+attr(r.customer_id)+'">ربات ۱</button>'+
        '<button class="btn small" data-act="onb-reverify2" data-id="'+attr(r.customer_id)+'">ربات ۲</button>'+
        '<button class="btn small" data-act="onb-revoke1" data-id="'+attr(r.customer_id)+'">قطع ۱</button>'+
        '<button class="btn small" data-act="onb-revoke2" data-id="'+attr(r.customer_id)+'">قطع ۲</button>'+
      '</td></tr>';
  }).join('');
}

function renderSubBots(d){
  const body=document.getElementById('subBotBody'); if(!body) return;
  const items=rows(d.sub_bots);
  body.innerHTML=items.length?items.map(function(b){
    return '<tr><td>'+num(b.account_id)+'</td>'+
      '<td><b>@'+esc(b.username||b.label||'—')+'</b><span class="sub">'+esc(b.label||'')+'</span></td>'+
      '<td>'+(b.enabled?badge('ok','فعال'):badge('muted','خاموش'))+'</td>'+
      '<td>'+(b.ai_enabled?badge('ok','روشن'):badge('muted','منوی معمولی'))+'</td>'+
      '<td>'+(b.running?badge('ok','در حال دریافت'):badge('warn','متوقف'))+'</td>'+
      '<td class="mono">'+num(b.menu_count)+' / '+num(b.button_count)+'</td>'+
      '<td class="mono">'+num(b.replies)+'</td>'+
      '<td><span class="sub">'+esc((b.last_error||'—').slice(0,90))+'</span></td>'+
      '<td class="actions">'+
        '<button class="btn sm primary" data-act="subbot-edit" data-id="'+attr(b.account_id)+'">ویرایش منو</button>'+
        '<button class="btn sm" data-act="subbot-ai-toggle" data-id="'+attr(b.account_id)+'" data-enabled="'+(b.ai_enabled?'0':'1')+'">'+(b.ai_enabled?'🤖 خاموش':'🤖 روشن')+'</button>'+
        '<button class="btn sm" data-act="subbot-toggle" data-id="'+attr(b.account_id)+'" data-enabled="'+(b.enabled?'0':'1')+'">'+(b.enabled?'توقف':'شروع')+'</button>'+
        '<button class="btn sm danger" data-act="subbot-remove" data-id="'+attr(b.account_id)+'">حذف</button>'+
      '</td></tr>';
  }).join(''):emptyRow(9);
  const c=document.getElementById('subBotsCount');
  if(c) c.textContent=num(items.length)+' ربات';
}

function officialSubBotWelcome(){
  const d=(S.data||{}).sub_bot_defaults||{};
  return d.welcome||'';
}

function subbotEdit(id){
  const bot=rows((S.data||{}).sub_bots).filter(function(b){return Number(b.account_id)===Number(id);})[0];
  if(!bot) return;
  const cfg=bot.config||{};
  S.subbot={account_id:bot.account_id,buttons:JSON.parse(JSON.stringify(cfg.buttons||[]))};
  const panel=document.getElementById('subbotEditorPanel');
  const form=document.getElementById('subbotSaveForm');
  if(!panel||!form) return;
  form.elements.namedItem('account_id').value=String(bot.account_id);
  form.elements.namedItem('welcome').value=cfg.welcome||officialSubBotWelcome();
  form.elements.namedItem('commands').value=(cfg.commands||[]).map(function(c){
    return c.command+'|'+c.description;
  }).join(String.fromCharCode(10));
  form.elements.namedItem('menus').value=JSON.stringify(cfg.menus||[],null,2);
  const name=document.getElementById('subEditorName');
  if(name) name.textContent='@'+(bot.username||bot.label||'');
  panel.style.display='block';
  renderSubButtons();
  panel.scrollIntoView({behavior:'smooth',block:'start'});
}

function renderSubButtons(){
  const body=document.getElementById('subButtonBody'); if(!body) return;
  const buttons=(S.subbot&&S.subbot.buttons)||[];
  body.innerHTML=buttons.length?buttons.map(function(b,index){
    return '<tr><td><b>'+esc(b.label)+'</b><span class="sub mono">'+esc(b.id)+'</span></td>'+
      '<td>'+esc(b.keyboard)+'</td><td>'+esc(b.action)+'</td><td class="mono">'+esc(b.menu)+'</td>'+
      '<td class="mono">'+esc(b.target||'—')+'</td><td>'+esc((b.response||'—').slice(0,70))+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-act="subbot-button-edit" data-index="'+index+'">ویرایش</button>'+
        '<button class="btn sm danger" data-act="subbot-button-del" data-index="'+index+'">حذف</button>'+
      '</td></tr>';
  }).join(''):emptyRow(7);
}

function routeTone(status){
  if(status==='published') return 'ok';
  if(status==='failed'||status==='needs_manager_review') return 'bad';
  if(status==='pending'||status==='publishing') return 'warn';
  return 'muted';
}

function renderRoutes(d){
  const payload=(d.publish_routes)||{};
  const routes=rows(payload.routes);
  const engines=rows(payload.engines);
  const summary=payload.summary||{};
  const sourceList=document.getElementById('routeSourceList');
  if(sourceList){
    sourceList.innerHTML=rows(d.route_sources).filter(function(s){
      return s.platform==='telegram';
    }).map(function(s){
      return '<option value="'+attr(s.external_id)+'">'+esc(s.title||s.external_id)+'</option>';
    }).join('');
  }
  const eh=document.getElementById('engineHealth');
  if(eh){
    eh.innerHTML=engines.map(function(e){
      return '<div><b>'+esc(faPlatform(e.platform))+'</b> '+badge(e.ok?'ok':'bad',e.ok?'آماده':'غیرفعال')+
        ' <span class="sub">'+esc(e.detail||'')+'</span></div>';
    }).join('')||'<div class="muted">موتوری ثبت نشده است.</div>';
  }
  const ec=document.getElementById('engineCount');
  if(ec) ec.textContent=num(engines.length)+' موتور';
  const sm=document.getElementById('routeSummary');
  if(sm) sm.textContent='مسیر: '+num(summary.routes||0)+' | فعال: '+num(summary.active_routes||0)+
    ' | مقصد: '+num(summary.destinations||0);
  if(!S.route && routes.length) S.route=Number(routes[0].id);
  const body=document.getElementById('routeBody');
  if(body){
    body.innerHTML=routes.length?routes.map(function(r){
      return '<tr><td>'+num(r.id)+'</td>'+
        '<td><b>'+esc(r.title)+'</b>'+(r.customer_code?'<span class="sub">'+esc(r.customer_code)+'</span>':'')+'</td>'+
        '<td class="mono">'+esc(r.source_channel||'—')+'</td>'+
        '<td>'+esc(r.publication_type)+'</td>'+
        '<td>'+(r.enabled?badge('ok','فعال'):badge('muted','غیرفعال'))+'</td>'+
        '<td class="mono">'+num(r.healthy)+' / '+num(r.blocked)+' / '+num(r.pending)+'</td>'+
        '<td class="actions">'+
          '<button class="btn sm primary" data-act="route-select" data-id="'+attr(r.id)+'">مقصدها</button>'+
          '<button class="btn sm" data-act="route-toggle" data-id="'+attr(r.id)+'" data-enabled="'+(r.enabled?'0':'1')+'">'+(r.enabled?'غیرفعال':'فعال')+'</button>'+
          '<button class="btn sm danger" data-act="route-remove" data-id="'+attr(r.id)+'">حذف</button>'+
        '</td></tr>';
    }).join(''):emptyRow(7);
  }
  const select=document.getElementById('routeDestRoute');
  if(select){
    const current=select.value;
    select.innerHTML=routes.map(function(r){
      return '<option value="'+attr(r.id)+'">#'+esc(r.id)+' — '+esc(r.title)+'</option>';
    }).join('');
    select.value=S.route?String(S.route):current;
  }
  const chosen=routes.filter(function(r){return Number(r.id)===Number(S.route);})[0];
  const title=document.getElementById('routeDestTitle');
  if(title) title.textContent=chosen?('#'+chosen.id+' '+chosen.title):'ابتدا یک مسیر بسازید.';
  const existing=document.getElementById('routeExisting');
  if(existing){
    const targets=rows(d.destinations).filter(function(x){
      return ['telegram','instagram','rubika'].indexOf(x.platform)>=0;
    });
    existing.innerHTML=targets.map(function(x){
      const dtype=x.platform==='instagram'?'story':(x.kind==='group'?'group':'channel');
      return '<label><input type="checkbox" data-platform="'+attr(x.platform)+'" data-type="'+attr(dtype)+
        '" data-external="'+attr(x.external_id)+'" data-title="'+attr(x.title||'')+'"> '+
        esc(faPlatform(x.platform))+' / '+esc(x.title||x.external_id)+'</label>';
    }).join('')||'<div class="muted">مقصدی ثبت نشده است؛ از فرم بالا اضافه کنید.</div>';
  }
  const dests=chosen?rows(chosen.destinations):[];
  const dbody=document.getElementById('routeDestBody');
  if(dbody){
    dbody.innerHTML=dests.length?dests.map(function(x){
      return '<tr><td>'+esc(x.platform_fa)+'</td><td>'+esc(x.destination_type_fa)+'</td>'+
        '<td>'+esc(x.title||x.external_id)+'<span class="sub mono">'+esc(x.external_id)+'</span></td>'+
        '<td>'+(x.enabled?badge('ok','روشن'):badge('muted','خاموش'))+'</td>'+
        '<td>'+badge(routeTone(x.health_status),x.health_status||'—')+'</td>'+
        '<td><span class="sub">'+esc((x.last_error||'—').slice(0,80))+'</span></td>'+
        '<td class="actions">'+
          '<button class="btn sm" data-act="route-dest-toggle" data-rd="'+attr(x.id)+'" data-enabled="'+(x.enabled?'0':'1')+'">'+(x.enabled?'خاموش':'روشن')+'</button>'+
          '<button class="btn sm danger" data-act="route-dest-remove" data-rd="'+attr(x.id)+'">حذف</button>'+
        '</td></tr>';
    }).join(''):emptyRow(7);
  }
}

/* --------------------------------------------- membership command center */
const MCC_PANE_VIEW={'mcc':'summary','mcc-bots':'bots','mcc-groups':'groups',
  'mcc-matrix':'matrix','mcc-tasks':'tasks','mcc-analytics':'analytics',
  'mcc-errors':'errors','mcc-control':'control'};
const MCC_CELL_TONE={verified:'ok',missing:'bad',bot_removed:'bad',unknown:'warn',
  unaddable:'warn',needs_review:'warn'};
function mccValue(id){const el=document.getElementById(id);return el?String(el.value||''):'';}
function mccAllow(){
  const box=document.getElementById('mccAllowTelegram');
  return !!(box&&box.checked);
}
function mccQuery(view){
  const params=new URLSearchParams();params.set('view',view);
  if(view==='bots'){params.set('search',mccValue('mccBotSearch'));params.set('state',mccValue('mccBotState')||'all');}
  if(view==='groups'){params.set('search',mccValue('mccGroupSearch'));params.set('status',mccValue('mccGroupStatus')||'all');params.set('only',mccValue('mccGroupOnly')||'all');params.set('scope',mccValue('mccGroupScope')||'all');}
  if(view==='matrix'){params.set('search',mccValue('mccMatrixSearch'));params.set('only',mccValue('mccMatrixOnly')||'all');params.set('scope',mccValue('mccMatrixScope')||'all');}
  if(view==='tasks'){params.set('search',mccValue('mccTaskSearch'));params.set('status',mccValue('mccTaskStatus')||'active');}
  if(view==='errors'){params.set('search',mccValue('mccErrorSearch'));params.set('kind',mccValue('mccErrorKind')||'all');}
  return params.toString();
}
function mccKpi(label,value,tone){
  return '<div class="kpi '+(tone||'')+'"><span>'+esc(label)+'</span><b>'+num(value)+'</b></div>';
}
function mccCell(status,label,title){
  const tone=MCC_CELL_TONE[status]||'muted';
  const text=label||status||'—';
  return '<span class="badge '+tone+'" title="'+attr(title||'')+'">'+esc(text)+'</span>';
}
async function loadMcc(pane){
  const view=MCC_PANE_VIEW[pane]; if(!view) return;
  let data={};
  try{ data=await api('/api/membership?'+mccQuery(view)); }
  catch(err){ toast('دریافت دادهٔ عضویت ناموفق: '+(err&&err.message?err.message:err),'bad'); return; }
  S.mcc=data;
  const notice=document.getElementById('mccNotice');
  if(data && data.available===false){
    // The schema has no matrix yet: say so, never draw a fake zero.
    if(notice){
      notice.style.display='block';
      notice.textContent=(data.message||'دادهٔ این بخش موجود نیست')+' — جدول‌های تازه‌ی این بخش ساخته نشده‌اند.';
    }
    toast(data.message||'دادهٔ این بخش موجود نیست','warn');
    return;
  }
  if(notice){ notice.style.display='none'; notice.textContent=''; }
  if(view==='summary') renderMccSummary(data);
  if(view==='bots') renderMccBots(data);
  if(view==='groups') renderMccGroups(data);
  if(view==='matrix') renderMccMatrix(data);
  if(view==='tasks') renderMccTasks(data);
  if(view==='analytics') renderMccAnalytics(data);
  if(view==='errors') renderMccErrors(data);
  if(view==='control'){renderMccControl(data);loadMccExtras();}
}
async function loadMccExtras(){
  try{ renderMccReputation(await api('/api/membership?view=reputation')); }catch(err){}
  try{ renderMccAudit(await api('/api/membership?view=audit')); }catch(err){}
  try{ renderMccCategories(await api('/api/membership?view=recovery')); }catch(err){}
  try{ renderMccIntegration(await api('/api/membership?view=integration')); }catch(err){}
}
function renderMccIntegration(data){
  const box=document.getElementById('mccIntegrationBody'); if(!box) return;
  const c=data.customers||{}; const co=data.cooperation||{}; const sep=data.separation||{};
  const stops=data.stops||{}; const links=data.links||{};
  box.innerHTML=[
    mccKpi('مشتریان',c.total), mccKpi('فعال',c.active,'ok'),
    mccKpi('معلق',c.suspended,'warn'),
    mccKpi('سهمیهٔ مصرف‌شده',c.quota_used), mccKpi('سهمیهٔ کل',c.quota_limit),
    mccKpi('در سقف سهمیه',c.at_quota,'bad'),
    mccKpi('گروه‌های همکاری',co.domain_groups),
    mccKpi('همکار فعال',co.active_helpers,'purple'),
    mccKpi('همکاران مشتری',links.both),
    mccKpi('ورود همکاری به سهمیه',sep.violations,sep.violations?'bad':'ok'),
    mccKpi('توقف همکاری',stops.cooperation_stop?'روشن':'خاموش',stops.cooperation_stop?'bad':'ok'),
    mccKpi('مکث فوروارد',stops.forwarding_paused?'روشن':'خاموش',stops.forwarding_paused?'warn':'ok')
  ].join('');
}
function renderMccControl(data){
  const s=data.summary||{}; const cfg=data.configuration||{};
  const box=document.getElementById('mccControlKpis');
  if(box){
    box.innerHTML=[
      mccKpi('توقف فوری',data.emergency_stop?'روشن':'خاموش',data.emergency_stop?'bad':'ok'),
      mccKpi('تخصیص خودکار',data.auto_reassign?'روشن':'خاموش',data.auto_reassign?'ok':'muted'),
      mccKpi('گروه‌های دامنه',s.groups_total),
      mccKpi('بیرون از دامنه',s.groups_out_of_scope,'muted'),
      mccKpi('مأموریت‌های فعال',s.missions_active,'warn'),
      mccKpi('همکاران فعال',s.helpers_active,'purple')
    ].join('');
  }
  const body=document.getElementById('mccSwitchBody');
  if(body){
    const items=rows((cfg.switches)||[]);
    body.innerHTML=items.map(function(it){
      const on=it.kind==='bool'?(it.value?'روشن':'خاموش'):String(it.value);
      return '<tr><td>'+esc(it.label_fa)+'<div class="sub mono">'+esc(it.key)+'</div></td>'+
        '<td>'+(it.kind==='bool'?badge(it.value?'ok':'muted',on):'<span class="mono">'+esc(on)+'</span>')+'</td>'+
        '<td><button class="btn sm" data-mcc="switch" data-key="'+attr(it.key)+'" data-kind="'+attr(it.kind)+'" data-value="'+attr(it.value)+'">تغییر</button></td></tr>';
    }).join('')||emptyRow(3);
  }
  const msg=document.getElementById('mccControlMsg');
  if(msg) msg.textContent=cfg.scope&&cfg.scope.label_fa?cfg.scope.label_fa:'آماده';
}
function renderMccReputation(data){
  const body=document.getElementById('mccReputationBody'); if(!body) return;
  const items=rows(data.table||[]);
  body.innerHTML=items.length?items.map(function(h){
    return '<tr><td>'+esc(h.name)+(h.needs_review?' '+badge('warn','بازبینی'):'')+'</td>'+
      '<td class="mono">'+num(h.score)+'</td><td>'+esc(h.level_fa)+'</td>'+
      '<td class="mono">'+num(h.completed)+'</td><td class="mono">'+num(h.rejected)+'</td>'+
      '<td class="mono">'+esc(String(h.success_rate))+'٪</td></tr>';
  }).join(''):emptyRow(6);
}
function renderMccCategories(data){
  const body=document.getElementById('mccCategoryBody'); if(!body) return;
  const cats=data.categories||{}; const fa=data.categories_fa||{};
  const keys=Object.keys(cats);
  body.innerHTML=keys.length?keys.map(function(key){
    return '<tr><td>'+esc(fa[key]||key)+'</td><td class="mono">'+num(cats[key]||0)+'</td>'+
      '<td class="mono">'+esc(key)+'</td></tr>';
  }).join(''):emptyRow(3);
}
function renderMccAudit(data){
  const body=document.getElementById('mccAuditBody'); if(!body) return;
  const items=rows(data.rows||[]);
  body.innerHTML=items.length?items.map(function(r){
    return '<tr><td class="mono">'+esc(timeText(r.created_at))+'</td><td>'+esc(r.actor||'—')+'</td>'+
      '<td>'+esc(r.action_fa||r.action||'—')+'</td>'+
      '<td class="mono">'+esc((r.entity_type||'')+(r.entity_id?('#'+r.entity_id):''))+'</td>'+
      '<td><span class="sub mono">'+esc((r.detail||'').slice(0,90))+'</span></td></tr>';
  }).join(''):emptyRow(5);
}
function renderMccSummary(data){
  const s=data.summary||{};
  const box=document.getElementById('mccKpis');
  if(!box) return;
  box.innerHTML=[
    mccKpi('گروه‌ها (کل)',s.groups_total),
    mccKpi('ربات‌های فعال',s.bots_active,'purple'),
    mccKpi('عضویت‌های موردنیاز',s.memberships_required),
    mccKpi('تأییدشده',s.memberships_verified,'ok'),
    mccKpi('ناقص',s.memberships_missing,'bad'),
    mccKpi('نامشخص',s.memberships_unknown,'warn'),
    mccKpi('گروه‌های مشکل‌دار',s.problem_groups,'bad'),
    mccKpi('مأموریت‌های فعال',s.missions_active,'warn'),
    mccKpi('مأموریت‌های تکمیل‌شده',s.missions_completed,'ok'),
    mccKpi('همکاران فعال',s.helpers_active,'purple')
  ].join('');
  const note=document.getElementById('mccSummaryNote');
  if(note){
    note.textContent=(s.note||'')+' گروه فعال: '+num(s.groups_enabled)+' | ربات کل: '+num(s.bots_total)+
      ' | گروه تکمیل‌شده: '+num(s.groups_completed)+' | گزارش باز: '+num(s.open_reports)+
      ' | همکار کل: '+num(s.helpers_total)+(s.generated_at?(' | '+timeText(s.generated_at)):'');
  }
  const problem=document.getElementById('navMccProblem');
  if(problem) problem.textContent=num(s.problem_groups);
  const errors=document.getElementById('navMccErrors');
  if(errors) errors.textContent=num((s.memberships_missing||0)+(s.memberships_unknown||0));
}
function renderMccBots(data){
  const body=document.getElementById('mccBotBody'); if(!body) return;
  const items=rows(data.rows);
  const count=document.getElementById('mccBotCount');
  if(count) count.textContent=num(items.length)+' از '+num(data.total||0)+' ربات';
  body.innerHTML=items.length?items.map(function(b){
    const tokenState=b.token_state==='ok'?badge('ok','سالم'):(b.token_state==='invalid'?badge('bad','نامعتبر'):badge('muted','بررسی‌نشده'));
    const name='@'+esc(b.username||('id:'+(b.account_id||b.id)))+(b.title?'<span class="sub sub-fa">'+esc(b.title)+'</span>':'');
    return '<tr><td>'+name+'</td>'+
      '<td>'+(b.active?badge('ok','فعال'):badge('muted','غیرفعال'))+'</td>'+
      '<td>'+tokenState+'</td>'+
      '<td class="mono">'+num(b.groups_verified)+' / '+num(b.groups_missing)+' / '+num(b.groups_unknown)+
        '<span class="sub">تأیید / ناقص / نامشخص</span></td>'+
      '<td><span class="sub">'+esc((b.last_error||'—').slice(0,80))+'</span></td>'+
      '<td class="mono">'+esc(timeText(b.last_checked_at))+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-mcc="bot-label" data-account="'+attr(b.account_id||'')+'">ویرایش نام</button>'+
        '<button class="btn sm" data-mcc="bot-toggle" data-id="'+attr(b.id)+'" data-active="'+(b.active?'0':'1')+'">'+(b.active?'غیرفعال':'فعال')+'</button>'+
        '<button class="btn sm" data-mcc="bot-check" data-id="'+attr(b.id)+'">بررسی توکن</button>'+
        '<button class="btn sm" data-mcc="bot-test" data-id="'+attr(b.id)+'">تست اتصال</button>'+
      '</td></tr>';
  }).join(''):emptyRow(7);
}
function renderMccGroups(data){
  const body=document.getElementById('mccGroupBody'); if(!body) return;
  const items=rows(data.rows);
  const count=document.getElementById('mccGroupCount');
  if(count) count.textContent=num(items.length)+' گروه';
  body.innerHTML=items.length?items.map(function(g){
    const missing=rows(g.missing_bots).map(function(b){return '@'+b.username;}).join('، ');
    return '<tr><td><b>'+esc(g.title)+'</b><span class="sub">'+esc(g.external_id)+'</span></td>'+
      '<td>'+badge(g.complete?'ok':'warn',g.status_fa||'—')+'</td>'+
      '<td>'+(g.assignable?badge('ok','قابل‌افزودن'):badge('bad','بدون راه ورود'))+'</td>'+
      '<td class="mono">'+num(g.bots_verified)+' / '+num(g.bots_total)+'</td>'+
      '<td><span class="sub">'+esc(missing||'—')+'</span></td>'+
      '<td class="mono">'+num(g.reports_open)+'</td>'+
      '<td>'+esc(g.assigned_helper||'—')+'</td>'+
      '<td class="actions">'+
        '<button class="btn sm" data-mcc="group-recheck" data-id="'+attr(g.id)+'">بررسی دستی</button>'+
        '<button class="btn sm" data-mcc="group-toggle" data-id="'+attr(g.id)+'" data-enabled="'+(g.enabled?'0':'1')+'">'+(g.enabled?'غیرفعال':'فعال')+'</button>'+
        '<button class="btn sm" data-mcc="group-edit" data-id="'+attr(g.id)+'">ویرایش</button>'+
      '</td></tr>';
  }).join(''):emptyRow(8);
}
function renderMccMatrix(data){
  const head=document.getElementById('mccMatrixHead');
  const body=document.getElementById('mccMatrixBody');
  if(!head||!body) return;
  const columns=rows(data.columns);
  const items=rows(data.rows);
  const count=document.getElementById('mccMatrixCount');
  if(count) count.textContent=num(items.length)+' گروه × '+num(columns.length)+' ربات';
  head.innerHTML='<tr><th>گروه</th>'+columns.map(function(c){
    return '<th>@'+esc(c.username||('id:'+c.id))+'</th>';
  }).join('')+'<th>وضعیت گروه</th></tr>';
  if(!columns.length){
    body.innerHTML='<tr><td colspan="2" class="empty">هیچ ربات فعالی ثبت نشده است؛ ماتریس معنایی ندارد.</td></tr>';
    return;
  }
  body.innerHTML=items.length?items.map(function(row){
    return '<tr><td><b>'+esc(row.title)+'</b><span class="sub">'+esc(row.external_id)+'</span></td>'+
      rows(row.cells).map(function(cell){
        return '<td>'+mccCell(cell.status,cell.status_fa,cell.error||cell.source||'')+'</td>';
      }).join('')+
      '<td>'+badge(row.bots_verified===row.bots_total?'ok':'warn',row.status_fa||'—')+'</td></tr>';
  }).join(''):emptyRow(columns.length+2);
}
function renderMccTasks(data){
  const body=document.getElementById('mccTaskBody'); if(!body) return;
  const items=rows(data.rows);
  const counts=data.counts||{};
  const count=document.getElementById('mccTaskCount');
  if(count) count.textContent=num(items.length)+' مأموریت | فعال '+num(counts.active)+' | تکمیل '+num(counts.completed)+' | منقضی '+num(counts.expired);
  body.innerHTML=items.length?items.map(function(t){
    const open=['assigned','in_progress','needs_review'].indexOf(t.status)>=0;
    const actions=open?(
      '<button class="btn sm" data-mcc="task-release" data-id="'+attr(t.id)+'">آزادسازی</button>'+
      '<input type="number" class="mcc-helper" min="1" placeholder="شناسهٔ همکار" style="width:100px" aria-label="شناسهٔ همکار برای تخصیص مجدد">'+
      '<button class="btn sm" data-mcc="task-reassign" data-id="'+attr(t.id)+'">تخصیص مجدد</button>'+
      '<button class="btn sm primary" data-mcc="task-approve" data-id="'+attr(t.id)+'">تأیید</button>'+
      '<button class="btn sm danger" data-mcc="task-reject" data-id="'+attr(t.id)+'">رد</button>'
    ):(
      '<button class="btn sm" data-mcc="helper-load" data-helper="'+attr(t.helper_id)+'">سابقه</button>'
    );
    return '<tr><td class="mono">'+num(t.id)+'</td>'+
      '<td><b>'+esc(t.title)+'</b><span class="sub">'+esc(t.external_id)+'</span></td>'+
      '<td>'+esc(t.helper||'—')+'<span class="sub">'+esc(t.telegram_user_id||'')+'</span></td>'+
      '<td>'+badge(t.status==='completed'?'ok':(t.status==='expired'||t.status==='failed'?'bad':'warn'),t.status_fa||t.status)+'</td>'+
      '<td class="mono">'+esc(rows(t.bots).map(function(b){return '@'+b;}).join(' '))+'</td>'+
      '<td class="mono">'+esc(timeText(t.assigned_at))+'<span class="sub">تا '+esc(timeText(t.expires_at))+'</span></td>'+
      '<td><span class="sub">'+esc((t.last_error||'—').slice(0,80))+'</span></td>'+
      '<td class="actions">'+actions+'</td></tr>';
  }).join(''):emptyRow(8);
}
function renderMccAnalytics(data){
  const box=document.getElementById('mccAnalyticsKpis');
  if(box){
    box.innerHTML=[
      mccKpi('گروه‌های تکمیل‌شده',data.groups_completed,'ok'),
      mccKpi('ربات‌های تأییدشده',data.bots_added_cells,'purple'),
      mccKpi('نرخ موفقیت',data.success_rate,'ok'),
      mccKpi('میانگین دقیقهٔ تکمیل',data.avg_minutes),
      mccKpi('مأموریت رهاشده',data.tasks_abandoned,'bad'),
      mccKpi('گزارش ردشده (اشتباه)',data.reports_dismissed,'warn'),
      mccKpi('گزارش پذیرفته‌شده',data.reports_accepted,'warn'),
      mccKpi('گزارش باز',data.reports_open,'warn')
    ].join('');
  }
  const body=document.getElementById('mccAnalyticsBody');
  if(!body) return;
  const items=rows(data.helpers);
  body.innerHTML=items.length?items.map(function(h){
    return '<tr><td>'+esc(h.name)+'<span class="sub mono">#'+esc(h.id)+'</span></td>'+
      '<td>'+statusBadge(h.status)+'</td><td class="mono">'+num(h.completed)+'</td>'+
      '<td class="mono">'+num(h.rejected)+'</td>'+
      '<td class="mono">'+esc(timeText(h.last_active_at))+'</td></tr>';
  }).join(''):emptyRow(5);
}
function renderMccErrors(data){
  const body=document.getElementById('mccErrorBody'); if(!body) return;
  const items=rows(data.rows);
  const count=document.getElementById('mccErrorCount');
  if(count) count.textContent=num(items.length)+' خطا';
  body.innerHTML=items.length?items.map(function(e){
    return '<tr><td class="mono">'+esc(timeText(e.created_at))+'</td>'+
      '<td>'+esc(e.type_fa)+'</td><td>'+esc(e.group)+'</td>'+
      '<td>'+esc(e.bot)+'</td><td>'+badge(MCC_CELL_TONE[e.status]||'muted',e.status_fa)+'</td>'+
      '<td class="mono">'+esc(e.error_code||'—')+'</td>'+
      '<td><span class="sub">'+esc((e.error||'—').slice(0,110))+'</span></td></tr>';
  }).join(''):emptyRow(7);
}
async function mccAct(action,btn){
  await guard(btn,async function(){
    const d=btn.dataset||{};
    if(action==='reload'){await loadMcc(S.pane);return;}
    if(action==='bot-label'){
      const label=prompt('نام نمایشی تازهٔ ربات:');
      if(!label) return;
      await post('/api/console/membership-bot-label',{account_id:Number(d.account),label:label});
      toast('نام ربات ذخیره شد','ok');await loadMcc('mcc-bots');return;
    }
    if(action==='bot-toggle'){
      await post('/api/console/membership-bot-toggle',{bot_id:Number(d.id),active:d.active==='1'});
      toast('وضعیت ربات تغییر کرد','ok');await loadMcc('mcc-bots');return;
    }
    if(action==='bot-check'||action==='bot-test'){
      const r=await post('/api/console/membership-'+action,{bot_id:Number(d.id),allow_telegram:mccAllow()});
      const res=r.result||{};
      if(!res.ran){toast(res.reason||'اجرا نشد','warn');return;}
      toast(res.ok?('توکن سالم است'+(res.username?(' (@'+res.username+')'):'')):('توکن نامعتبر: '+(res.error||'دلیل نامشخص')),res.ok?'ok':'bad');
      await loadMcc('mcc-bots');return;
    }
    if(action==='group-recheck'){
      const r=await post('/api/console/membership-group-recheck',{group_id:Number(d.id),allow_telegram:mccAllow()});
      const res=r.result||{};
      if(!res.ran){toast(res.reason||'اجرا نشد','warn');return;}
      const out=res.result||{};
      toast('بررسی انجام شد: تأیید '+num(out.verified)+' | ناقص '+num(out.missing)+' | نامشخص '+num(out.unknown),'ok');
      await loadMcc('mcc-groups');return;
    }
    if(action==='group-toggle'){
      await post('/api/console/membership-group-toggle',{group_id:Number(d.id),enabled:d.enabled==='1'});
      toast('وضعیت گروه تغییر کرد','ok');await loadMcc('mcc-groups');return;
    }
    if(action==='group-edit'){
      const title=prompt('عنوان تازهٔ گروه (خالی = بدون تغییر):');
      if(title===null) return;
      const link=prompt('لینک دعوت تازه (خالی = بدون تغییر):');
      const payload={group_id:Number(d.id)};
      if(title.trim()) payload.title=title.trim();
      if(link!==null && link.trim()) payload.invite_link=link.trim();
      if(Object.keys(payload).length===1){toast('هیچ تغییری داده نشد','warn');return;}
      await post('/api/console/membership-group-update',payload);
      toast('گروه به‌روز‌رسانی شد','ok');await loadMcc('mcc-groups');return;
    }
    if(action==='task-release'){
      if(!confirm('این مأموریت آزاد شود و گروه به صف برگردد؟')) return;
      await post('/api/console/membership-task-release',{task_id:Number(d.id)});
      toast('مأموریت آزاد شد','ok');await loadMcc('mcc-tasks');return;
    }
    if(action==='task-reassign'){
      const input=btn.parentElement?btn.parentElement.querySelector('.mcc-helper'):null;
      const helperId=Number(input?input.value:0);
      if(!helperId){toast('شناسهٔ عددی همکار را وارد کن','warn');return;}
      await post('/api/console/membership-task-reassign',{task_id:Number(d.id),helper_id:helperId});
      toast('مأموریت به همکار تازه تخصیص یافت','ok');await loadMcc('mcc-tasks');return;
    }
    if(action==='task-approve'){
      if(!confirm('این مأموریت تأیید شود؟ عضویت همهٔ ربات‌ها «تأیید دستی مدیر» ثبت می‌شود.')) return;
      await post('/api/console/membership-task-approve',{task_id:Number(d.id)});
      toast('مأموریت تأیید شد','ok');await loadMcc('mcc-tasks');return;
    }
    if(action==='task-reject'){
      const note=prompt('دلیل رد مأموریت (اختیاری):')||'';
      await post('/api/console/membership-task-reject',{task_id:Number(d.id),note:note});
      toast('مأموریت رد شد','warn');await loadMcc('mcc-tasks');return;
    }
    if(action==='health-scan'){
      const dry=!!(document.getElementById('mccControlDryRun')||{}).checked;
      const res=await runTask('/api/console/membership-health-scan',{dry_run:dry});
      const out=(res&&res.result)||res||{};
      const cells=out.cells_by_status||out.statuses||{};
      toast((dry?'پیش‌نمایش':'بررسی')+' سلامت: گروه '+num(out.checked_groups)+' | بررسی '+num(out.checks)+' | تأیید '+num(cells.verified||0)+' | ناقص '+num(cells.missing||0)+(out.stopped?' | متوقف':''),'ok');
      await loadMcc('mcc-control');return;
    }
    if(action==='reconcile'||action==='recovery-apply'){
      const dry=!!(document.getElementById('mccControlDryRun')||{}).checked;
      const r=await post('/api/console/membership-'+action,{dry_run:dry});
      if(action==='reconcile') toast('هم‌ترازی: اصلاح '+num(r.fixed)+' رکورد از '+num(r.checked)+(dry?' (آزمایشی)':''),'ok');
      else toast('اقدام خطاها: '+num(r.applied)+' مورد'+(dry?' (آزمایشی)':''),'ok');
      await loadMcc('mcc-control');return;
    }
    if(action==='assign-due'){
      const dry=!!(document.getElementById('mccControlDryRun')||{}).checked;
      const r=await post('/api/console/membership-assign-due',{limit:5,dry_run:dry});
      if(r.state==='auto_off'){toast('تخصیص خودکار خاموش است؛ از کلید روشنش کن','warn');return;}
      if(r.state==='stopped'){toast('توقف فوری روشن است','warn');return;}
      toast('تخصیص خودکار: '+num(r.assigned)+' مأموریت'+(dry?' (آزمایشی)':''),'ok');
      await loadMcc('mcc-control');return;
    }
    if(action==='group-add'){
      const box=document.getElementById('mccGroupImport');
      const text=box?box.value:'';
      if(!text.trim()){toast('هر خط یک گروه بنویس','warn');return;}
      const r=await post('/api/console/membership-group-add',{text:text});
      const imported=(r.imported||[]).length, skipped=(r.duplicates||[]).length;
      const msg=document.getElementById('mccGroupAddMsg');
      if(msg) msg.textContent='افزوده: '+num(imported)+' · تکراری: '+num(skipped);
      if(box) box.value='';
      toast('گروه تازه: '+num(imported)+(skipped?' ('+num(skipped)+' تکراری)':''),'ok');
      await loadMcc('mcc-groups');return;
    }
    if(action==='switch'){
      let value=null;
      if(d.kind==='bool') value=!(d.value==='1'||d.value==='True'||d.value==='true');
      else{
        const entered=prompt('مقدار عددی تازه:');
        if(entered===null) return;
        value=Number(entered);
      }
      await post('/api/console/membership-switch',{key:d.key,value:value});
      toast('کلید '+d.key+' ذخیره شد','ok');await loadMcc('mcc-control');return;
    }
    if(action==='emergency-stop'){
      const on=confirm('توقف فوری روشن شود؟ (تخصیص و اسکن جدید متوقف می‌شود، وضعیت موجود حفظ می‌شود)')?true:false;
      const r=await post('/api/console/membership-emergency-stop',{on:on});
      toast(r.value?'توقف فوری روشن شد':'توقف فوری خاموش شد',r.value?'warn':'ok');
      await loadMcc('mcc-control');return;
    }
    if(action==='helper-load'){
      const id=Number(d.helper||mccValue('mccHelperId'));
      const box=document.getElementById('mccHelperPanel');
      if(!id){toast('شناسهٔ همکار را وارد کن','warn');return;}
      const data=await api('/api/membership?view=helper&helper_id='+encodeURIComponent(id));
      if(!box) return;
      const h=data.helper||{};
      box.textContent='همکار: '+(h.name||'—')+' | وضعیت: '+(h.status||'—')+
        ' | تکمیل: '+num(h.completed)+' | رد: '+num(h.rejected)+
        ' | مأموریت‌ها: '+num(rows(data.tasks).length)+' | گزارش‌ها: '+num(rows(data.reports).length);
      return;
    }
  });
}
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  const btn=e.target.closest('[data-mcc]');
  if(btn) mccAct(btn.dataset.mcc,btn);
});
document.addEventListener('submit',function(e){
  const form=e.target;
  if(!form||form.getAttribute('data-form')!=='mcc-bot-add') return;
  e.preventDefault();
  guard(form.querySelector('button[type=submit]'),async function(){
    const name=String(form.elements.namedItem('name').value||'').trim();
    const token=String(form.elements.namedItem('token').value||'').trim();
    if(!name||!token){toast('نام و توکن ربات را وارد کن','warn');return;}
    const r=await post('/api/console/membership-bot-add',{name:name,token:token,allow_telegram:mccAllow()});
    const res=r.result||{};
    form.reset();
    if(!res.ran){toast((res.reason||'اجرا نشد')+'؛ ربات تأییدنشده ذخیره شد','warn');}
    else if(res.bot&&res.bot.verified){toast('ربات افزوده و تأیید شد','ok');}
    else{toast('ربات ذخیره شد ولی تأیید نشد: '+((res.bot&&res.bot.error)||'دلیل نامشخص'),'warn');}
    await loadMcc('mcc-bots');
  });
});

async function loadGroups(){
  const customer=document.getElementById('groupCustomer');
  const list=document.getElementById('groupList');
  const hint=document.getElementById('groupHint');
  const d=S.data||{};
  if(!customer||!list) return;
  const customerId=customer.value;
  if(!customerId){ if(hint) hint.textContent='ابتدا مشتری را انتخاب کنید.'; return; }
  try{
    const payload=await api('/api/console');
    const chosen=rows(payload.customers).filter(function(c){return String(c.customer_id)===String(customerId);})[0]||{};
    list.innerHTML=rows(payload.destinations).slice(0,300).map(function(dest){
      return '<label><input type="checkbox" value="'+attr(dest.id)+'"> '+esc(dest.title)+'</label>';
    }).join('');
    if(hint) hint.textContent='سقف پلن: '+String(chosen.max_destinations||'نامحدود')+' — انتخاب بیشتر به‌صورت تصادفی محدود می‌شود.';
  }catch(err){toast(err.message,'bad');}
}

async function applyGroups(btn){
  const customer=document.getElementById('groupCustomer');
  const customerId=customer?customer.value:'';
  if(!customerId){toast('ابتدا مشتری را انتخاب کنید.','warn');return;}
  const ids=$$('#groupList input[type=checkbox]').filter(function(i){return i.checked;}).map(function(i){return Number(i.value);});
  await post('/api/console/select-groups',{customer_id:Number(customerId),destination_ids:ids});
  toast('انتخاب گروه‌ها ذخیره شد ('+num(ids.length)+' گروه)','ok');
  await refresh();
}

async function handleAct(act,el){
  const id=el.dataset.id||'';
  await guard(el,async function(){
    const d=S.data||{};
    if(act==='refresh'){await refresh();toast('داده‌ها به‌روزرسانی شد','ok');return;}
    if(act==='global-stop'){
      const stopped=!!(d.status&&d.status.global_stop);
      if(!confirm(stopped?'ارسال‌ها دوباره فعال شوند؟':'تمام ارسال‌ها متوقف شوند؟')) return;
      await post('/api/global-stop',{stop:!stopped});
      toast(stopped?'ارسال فعال شد':'توقف سراسری فعال شد',stopped?'ok':'warn');
      await refresh();return;
    }
    if(act==='groups-load'){await loadGroups();return;}
    if(act==='dest-clipboard'){
      const box=document.querySelector('form[data-form="destination-import"] textarea[name="text"]');
      if(!box) return;
      try{
        const text=(await navigator.clipboard.readText()).trim();
        if(!text){toast('کلیپ‌بورد خالی است','warn');return;}
        box.value=text;
        toast('لینک‌ها از کلیپ‌بورد خوانده شدند','ok');
      }catch(err){toast('دسترسی به کلیپ‌بورد نبود','bad');}
      return;
    }
    if(act==='tunnel-core-install'){
      const out=document.getElementById('tunnelCoreMsg');
      if(out) out.textContent='در حال دانلود و نصب هستهٔ xray… ممکن است تا چند لحظه طول بکشد.';
      try{
        const r=await post('/api/console/tunnel-core-install',{});
        const res=r.result||{};
        if(out) out.textContent=res.ok?('✅ نصب شد: '+res.version+' — مسیر: '+res.path):('نصب نشد: '+(res.error||'دلیل نامشخص'));
        toast(res.ok?'هستهٔ xray نصب شد':'نصب هسته ناموفق',res.ok?'ok':'bad');
        await refresh();
      }catch(err){
        if(out) out.textContent='نصب نشد: '+(err&&err.message?err.message:err);
        throw err;
      }
      return;
    }
    if(act==='tunnel-clipboard'){
      const box=document.querySelector('form[data-form="tunnel-import"] textarea[name="text"]');
      if(!box){return;}
      try{
        const text=(await navigator.clipboard.readText()).trim();
        if(!text){toast('کلیپ‌بورد خالی است','warn');return;}
        box.value=text;
        toast('لینک‌ها از کلیپ‌بورد خوانده شدند','ok');
      }catch(err){
        box.focus();
        toast('اجازهٔ خواندن کلیپ‌بورد داده نشد؛ با Ctrl+V داخل کادر پیست کن','warn');
      }
      return;
    }
    if(act==='onb-check'){
      await post('/api/console/onboarding-check',{customer_id:Number(id)});
      toast('بررسی عضویت کانال انجام شد','ok');await refresh();return;}
    if(act==='onb-dest'){
      const valueOf=function(row,sel){const node=row?row.querySelector(sel):null;return node?node.value:'';};
      const tr=el.closest('tr');
      const chatRef=(valueOf(tr,'.onb-ref')||'').trim();
      const slot=Number(valueOf(tr,'.onb-slot')||1);
      if(!chatRef){toast('نشانی مقصد (@username یا شناسهٔ عددی) را وارد کنید','warn');return;}
      const r=await post('/api/console/onboarding-destination',{customer_id:Number(id),slot:slot,chat_ref:chatRef});
      const res=r.result||{};
      const title=res.chat_title?('«'+res.chat_title+'» '):'';
      const line=title+'عضو: '+(res.is_member?'بله':'خیر')+' | ارسال: '+(res.can_send?'مجاز':'غیرمجاز')+(res.error?(' | '+res.error):'');
      const out=tr?tr.querySelector('.onb-dest-result'):null;
      if(out){out.textContent=line;out.className='sub onb-dest-result '+(res.status==='verified'?'ok':'bad');}
      toast((res.status==='verified'?'دسترسی تأیید شد: ':'دسترسی تأیید نشد: ')+line,res.status==='verified'?'ok':'bad');
      return;}
    if(act==='onb-reverify1'||act==='onb-reverify2'){
      await post('/api/console/onboarding-reverify',{customer_id:Number(id),slot:act==='onb-reverify1'?1:2});
      toast('ربات بررسی مجدد شد','ok');await refresh();return;}
    if(act==='onb-revoke1'||act==='onb-revoke2'){
      const slot=act==='onb-revoke1'?1:2;
      if(!confirm('ربات '+(slot===1?'۱':'۲')+' از این مشترک قطع شود؟')) return;
      await post('/api/console/onboarding-revoke',{customer_id:Number(id),slot:slot});
      toast('ربات قطع شد','warn');await refresh();return;}
    if(act==='onb-verify-all'){
      const r=await post('/api/console/onboarding-verify-all',{});
      const res=r.result||{};
      toast('بازبینی '+num(res.checked||0)+' مشترک؛ تغییر: '+num(res.changed||0),'ok');await refresh();return;}
    if(act==='route-select'){S.route=Number(id);renderRoutes(S.data||{});return;}
    if(act==='route-toggle'){
      const enabled=el.dataset.enabled==='1';
      await post('/api/console/route-toggle',{route_id:Number(id),enabled:enabled});
      toast(enabled?'مسیر فعال شد (از پست بعدی)':'مسیر غیرفعال شد','ok');await refresh();return;}
    if(act==='route-remove'){
      if(!confirm('این مسیر و همهٔ مقصدهایش حذف شود؟')) return;
      await post('/api/console/route-delete',{route_id:Number(id)});
      if(Number(S.route)===Number(id)) S.route=null;
      toast('مسیر حذف شد','ok');await refresh();return;}
    if(act==='route-health'){
      const r=await post('/api/console/route-refresh',{});
      toast('سلامت مقصدها بازخوانی شد؛ تغییر: '+num((r.result||{}).updated||0),'ok');await refresh();return;}
    if(act==='route-add-checked'){
      if(!S.route){toast('ابتدا یک مسیر انتخاب کنید','warn');return;}
      const boxes=$$('#routeExisting input[type=checkbox]').filter(function(i){return i.checked;});
      if(!boxes.length){toast('حداقل یک مقصد را تیک بزنید','warn');return;}
      let added=0;
      for(const box of boxes){
        await post('/api/console/route-destination-add',{
          route_id:Number(S.route),platform:box.dataset.platform,
          destination_type:box.dataset.type,external_id:box.dataset.external,
          title:box.dataset.title||''
        });
        added++;
      }
      toast(num(added)+' مقصد به مسیر اضافه شد','ok');await refresh();return;}
    if(act==='route-dest-toggle'){
      const enabled=el.dataset.enabled==='1';
      await post('/api/console/route-destination-toggle',{route_destination_id:Number(el.dataset.rd),enabled:enabled});
      toast(enabled?'مقصد روشن شد':'مقصد خاموش شد','ok');await refresh();return;}
    if(act==='route-dest-remove'){
      if(!confirm('این مقصد از مسیر حذف شود؟')) return;
      await post('/api/console/route-destination-remove',{route_destination_id:Number(el.dataset.rd)});
      toast('مقصد حذف شد','ok');await refresh();return;}
    if(act==='groups-apply'){await applyGroups(el);return;}
    if(act==='bot-admins'){
      const b=rows((S.data||{}).bots).filter(function(x){return String(x.id)===String(id);})[0]||{};
      const current=(b.admin_ids||[]).join(', ')||'—';
      const value=prompt('مدیران اضافه‌شدهٔ این ربات: '+current+' — شناسهٔ عددی مدیر جدید را وارد کن؛ برای حذف، جلوی شناسه علامت - بگذار (مثال: -123456789)');
      if(!value) return;
      const raw=value.trim();
      const remove=raw.charAt(0)==='-';
      const uid=remove?raw.slice(1).trim():raw;
      if(uid.length<4||uid.length>32||![].every.call(uid,function(c){return c>='0'&&c<='9';})){toast('شناسهٔ عددی معتبر نیست','bad');return;}
      const r=await post(remove?'/api/console/bot-admin-remove':'/api/console/bot-admin-add',{account_id:Number(id),telegram_user_id:uid});
      if(r&&r.ok===false){toast((r.error||'ثبت نشد'),'bad');return;}
      toast(remove?'مدیر حذف شد':'مدیر اضافه شد؛ به‌محض اجرای زنده، منو برایش باز است','ok');
      await refresh();return;
    }
    if(act==='bot-verify'){
      const r=await post('/api/console/verify-bot',{account_id:Number(id)});
      toast(r.result&&r.result.ok?'ربات تأیید شد':'تأیید ناموفق: '+((r.result||{}).error||''),r.result&&r.result.ok?'ok':'bad');
      await refresh();return;
    }
    if(act==='bot-toggle'){
      const enabled=el.dataset.enabled==='1';
      await post('/api/console/toggle-bot',{account_id:Number(id),enabled:enabled});
      toast(enabled?'ربات فعال شد':'ربات غیرفعال شد','ok');await refresh();return;
    }
    if(act==='bot-remove'){
      if(!confirm('این ربات حذف شود؟ این عمل قابل بازگشت نیست.')) return;
      await post('/api/console/remove-bot',{account_id:Number(id)});
      toast('ربات حذف شد','ok');await refresh();return;
    }
    if(act==='cred-remove'){
      if(!confirm('این اعتبارنامه حذف شود؟')) return;
      await post('/api/console/remove-api-credential',{credential_id:Number(id)});
      toast('اعتبارنامه حذف شد','ok');await refresh();return;
    }
    if(act==='tunnel-select'){
      await post('/api/console/tunnel-select',{profile_id:Number(id)});
      toast('پروفایل فعال شد','ok');await refresh();return;
    }
    if(act==='tunnel-connect'){
      const r=await post('/api/console/tunnel-connect',{});
      toast(r.result&&r.result.ok?'تونل متصل شد':'اتصال ناموفق',r.result&&r.result.ok?'ok':'bad');
      await refresh();return;
    }
    if(act==='tunnel-disconnect'){
      await post('/api/console/tunnel-disconnect',{});
      toast('تونل قطع شد','warn');await refresh();return;
    }
    if(act==='tunnel-test'){
      const r=await post('/api/console/tunnel-test',{});
      toast(r.result&&r.result.ok?'آزمون موفق':'آزمون ناموفق',r.result&&r.result.ok?'ok':'bad');
      await refresh();return;
    }
    if(act==='tunnel-remove'){
      if(!confirm('این پروفایل تونل حذف شود؟')) return;
      await post('/api/console/tunnel-remove',{profile_id:Number(id)});
      toast('پروفایل حذف شد','ok');await refresh();return;
    }
    if(act==='session-check'){
      const result=await runTask('/api/console/session-check',{account_id:Number(id)});
      toast(result&&result.ok?'سشن سالم است':'سشن: '+((result||{}).status||'خطا'),result&&result.ok?'ok':'bad');
      await refresh();return;
    }
    if(act==='session-toggle'){
      const enabled=el.dataset.enabled==='1';
      if(!enabled&&!confirm('این سشن غیرفعال شود؟')) return;
      await post('/api/console/session-toggle',{account_id:Number(id),enabled:enabled});
      toast(enabled?'سشن فعال شد':'سشن غیرفعال شد','ok');await refresh();return;
    }
    if(act==='session-logout'){
      if(!confirm('خروج امن: سشن روی سرور لغو و فایل محلی حذف شود؟')) return;
      const result=await runTask('/api/console/session-logout',{account_id:Number(id),revoke:true});
      toast('خروج انجام شد ('+num((result||{}).removed&&result.removed.length)+' فایل)','ok');
      await refresh();return;
    }
    if(act==='session-attach-cred'){
      const account=document.getElementById('sessionAccount').value;
      const credential=document.getElementById('sessionCredential2').value;
      if(!account||!credential){toast('سشن و اعتبارنامه را انتخاب کنید.','warn');return;}
      await post('/api/console/session-credential',{account_id:Number(account),credential_id:Number(credential)});
      toast('اعتبارنامه متصل شد','ok');await refresh();return;
    }
    if(act==='session-attach-tunnel'){
      const account=document.getElementById('sessionAccount').value;
      const tunnel=document.getElementById('sessionTunnel2').value;
      if(!account){toast('سشن را انتخاب کنید.','warn');return;}
      await post('/api/console/session-tunnel',{account_id:Number(account),tunnel_profile_id:tunnel?Number(tunnel):null});
      toast('تونل سشن به‌روزرسانی شد','ok');await refresh();return;
    }
    if(act==='customer-credit'){
      const raw=prompt('مقدار تغییر اعتبار (مثبت یا منفی):','100');
      if(raw===null) return;
      if(!/^-?[0-9]+$/.test(raw.trim())) throw new Error('عدد صحیح وارد کنید.');
      await post('/api/console/credits',{customer_id:Number(id),delta:Number(raw),reason:'کنسول'});
      toast('اعتبار اعمال شد','ok');await refresh();return;
    }
    if(act==='customer-status'){
      const current=el.dataset.status||'active';
      const next=current==='active'?'suspended':'active';
      if(!confirm(next==='suspended'?'این مشتری تعلیق شود؟':'این مشتری فعال شود؟')) return;
      await post('/api/console/customer-status',{customer_id:Number(id),status:next});
      toast('وضعیت مشتری تغییر کرد','ok');await refresh();return;
    }
    if(act==='customer-rename'){
      const name=prompt('نام نمایشی دلخواه این مشتری:',el.dataset.name||'');
      if(!name||!name.trim()) return;
      await post('/api/console/rename-customer',{customer_id:Number(id),name:name.trim()});
      toast('نام نمایشی ذخیره شد','ok');await refresh();return;
    }
    if(act==='customer-plan'){
      const current=el.dataset.plan||'';
      const plan=prompt('کد پلن جدید:',current);
      if(!plan) return;
      if(!confirm('پلن مشتری به «'+plan.trim()+'» تغییر کند؟ در صورت کاهش سقف، گروه‌های مازاد غیرفعال می‌شوند.')) return;
      await post('/api/console/plan',{customer_id:Number(id),plan_code:plan.trim()});
      toast('پلن تغییر کرد','ok');await refresh();return;
    }
    if(act==='customer-extend'){
      const raw=prompt('چند روز تمدید شود؟','30');
      if(raw===null) return;
      if(!/^[0-9]+$/.test(raw.trim())) throw new Error('عدد روز معتبر نیست.');
      await post('/api/console/extend',{customer_id:Number(id),days:Number(raw)});
      toast('اشتراک تمدید شد','ok');await refresh();return;
    }
    if(act==='customer-daily'){
      const raw=prompt('سهمیه روزانه (0 = نامحدود):','50');
      if(raw===null) return;
      if(!/^[0-9]+$/.test(raw.trim())) throw new Error('عدد معتبر نیست.');
      await post('/api/console/daily-quota',{customer_id:Number(id),quota:Number(raw),enabled:true});
      toast('سهمیه روزانه ذخیره شد','ok');await refresh();return;
    }
    if(act==='dest-toggle'){
      const enabled=el.dataset.enabled==='1';
      if(!enabled&&!confirm('این مقصد غیرفعال شود؟')) return;
      await post('/api/toggle-destination',{id:Number(id),enabled:enabled});
      toast(enabled?'مقصد فعال شد':'مقصد غیرفعال شد','ok');await refresh();return;
    }
    if(act==='review'){
      const approve=el.dataset.approve==='1';
      if(!approve&&!confirm('این مرسوله رد شود؟')) return;
      await post('/api/approve',{id:Number(id),approve:approve});
      toast(approve?'به صف بازگشت':'رد شد',approve?'ok':'warn');await refresh();return;
    }
    if(act==='rule-toggle'){
      const enabled=el.dataset.enabled==='1';
      if(!confirm(enabled?'این قاعده مودریشن روشن شود؟':'این قاعده مودریشن خاموش شود؟')) return;
      await post('/api/console/moderation-rule',{rule_id:Number(id),enabled:enabled});
      toast(enabled?'قاعده روشن شد':'قاعده خاموش شد','ok');await refresh();return;
    }
    if(act==='event-review'){
      await post('/api/console/moderation-event',{event_id:Number(id)});
      toast('رویداد علامت خورد','ok');await refresh();return;
    }
    if(act==='helper-assign'){
      if(!confirm('یک دسته وظیفه جدید به این همکار تخصیص یابد؟')) return;
      const r=await post('/api/console/helper-assign',{helper_id:Number(id)});
      toast(r.result&&r.result.ok?'دسته تخصیص یافت':'دسته‌ای آزاد نیست',r.result&&r.result.ok?'ok':'warn');
      await refresh();return;
    }
    if(act==='chain-message'){
      const text=prompt('متن پیام زنجیره:','');
      if(!text||!text.trim()) return;
      await post('/api/console/chain-message',{chain_id:Number(id),text:text});
      toast('پیام اضافه شد','ok');await refresh();return;
    }
    if(act==='chain-run'){
      if(!confirm('یک چرخه واقعی اجرا و پیام‌ها به صف ارسال شود؟')) return;
      const r=await post('/api/console/chain-run',{chain_id:Number(id)});
      toast(r.result&&r.result.ok?'چرخه اجرا شد':'اجرا نشد: '+((r.result||{}).reason||''),r.result&&r.result.ok?'ok':'warn');
      await refresh();return;
    }
    if(act==='gap-resolve'){
      if(!confirm('این گسست بسته شود؟')) return;
      await post('/api/resolve-gap',{id:Number(id)});
      toast('گسست بسته شد','ok');await refresh();return;
    }
    if(act==='subbot-edit'){subbotEdit(Number(id));return;}
    if(act==='subbot-cancel'){
      const panel=document.getElementById('subbotEditorPanel');
      if(panel) panel.style.display='none';
      S.subbot=null;return;
    }
    if(act==='subbot-welcome-reset'){
      const form=document.getElementById('subbotSaveForm');
      if(form) form.elements.namedItem('welcome').value=officialSubBotWelcome();
      toast('متن رسمی در فیلد قرار گرفت؛ برای اعمال، ذخیره را بزنید.','ok');return;
    }
    if(act==='subbot-start-all'){
      const r=await post('/api/console/sub-bot-start-all',{});
      const res=r.result||{};
      const errors=rows(res.errors);
      toast(num(res.running||0)+' از '+num(res.total||0)+' ربات در حال اجراست'+(errors.length?' — '+esc(errors[0]):''),res.running?'ok':'warn');
      await refresh();return;
    }
    if(act==='subbot-profile-apply'){
      if(!confirm('نام، بیو و عکس پروفایل ربات‌ها روی تلگرام اعمال شود؟')) return;
      const r=await post('/api/console/sub-bot-profile-apply',{});
      const res=r.result||{};
      const done=(res.applied||[]).length;
      const failed=rows(res.failed);
      const photoIssue=(res.applied||[]).filter(x=>x.photo_error).length;
      let msg=num(done)+' ربات پروفایل گرفت';
      if(photoIssue) msg+=' — عکس '+num(photoIssue)+' ربات اعمال نشد';
      if(failed.length) msg+=' — خطا: '+esc(String(failed[0].error||''));
      toast(msg,res.ok&&!failed.length?'ok':'warn');
      await refresh();return;
    }
    if(act==='subbot-branding-sync'){
      if(!confirm('متن و منوی همهٔ ربات‌های زیرمجموعه به قالب رسمی ارتقا یابد؟')) return;
      const r=await post('/api/console/sub-bot-branding-sync',{});
      const res=r.result||{};
      toast(num((res.upgraded||[]).length)+' ربات ارتقا یافت',res.ok?'ok':'warn');
      await refresh();return;
    }
    if(act==='subbot-toggle'){
      const enabled=el.dataset.enabled==='1';
      await post('/api/console/sub-bot-toggle',{account_id:Number(id),enabled:enabled});
      toast(enabled?'موتور پاسخ‌گویی روشن شد':'ربات متوقف شد','ok');await refresh();return;
    }
    if(act==='subbot-ai-toggle'){
      const enabled=el.dataset.enabled==='1';
      await post('/api/console/sub-bot-ai-toggle',{account_id:Number(id),enabled:enabled});
      toast(enabled?'پاسخ هوشمند این ربات روشن شد':'این ربات به منوی معمولی برگشت','ok');await refresh();return;
    }
    if(act==='subbot-remove'){
      if(!confirm('این ربات زیرمجموعه و توکن ذخیره‌شده حذف شوند؟')) return;
      await post('/api/console/sub-bot-remove',{account_id:Number(id)});
      const panel=document.getElementById('subbotEditorPanel');
      if(panel) panel.style.display='none';
      S.subbot=null;toast('ربات حذف شد','ok');await refresh();return;
    }
    if(act==='subbot-button-del'){
      if(!S.subbot) return;
      S.subbot.buttons.splice(Number(el.dataset.index),1);
      renderSubButtons();return;
    }
    if(act==='subbot-button-edit'){
      if(!S.subbot) return;
      const b=S.subbot.buttons[Number(el.dataset.index)];
      if(!b) return;
      const label=prompt('متن دکمه:',b.label); if(label===null) return;
      const keyboard=prompt('کیبورد (reply یا inline):',b.keyboard); if(keyboard===null) return;
      const action=prompt('اکشن (text / menu / url / help = جریان همکاری):',b.action); if(action===null) return;
      const menu=prompt('منوی میزبان:',b.menu); if(menu===null) return;
      const target=prompt('هدف (id زیرمنو یا URL):',b.target||''); if(target===null) return;
      const response=prompt('پاسخ متنی:',b.response||''); if(response===null) return;
      b.label=label.trim();b.keyboard=keyboard.trim();b.action=action.trim();
      b.menu=menu.trim();b.target=target.trim();b.response=response.trim();
      renderSubButtons();return;
    }
  });
}

document.addEventListener('click',function(e){
  const nav=e.target.closest('[data-pane]');
  if(nav){showPane(nav.dataset.pane);return;}
  const el=e.target.closest('[data-act]');
  if(el){handleAct(el.dataset.act,el);}
});

document.addEventListener('submit',function(e){
  const form=e.target.closest('form[data-form]');
  if(!form) return;
  e.preventDefault();
  const kind=form.dataset.form;
  const submitter=e.submitter;
  const val=function(name){
    const field=form.elements.namedItem(name);
    return field?String(field.value||'').trim():'';
  };
  guard(submitter||form.querySelector('button[type=submit]'),async function(){
    if(kind==='destination-import'){
      const text=val('text');
      if(!text){toast('حداقل یک لینک بگذار','warn');return;}
      const r=await post('/api/console/destination-import',{text:text,account_id:Number(val('account_id')||0)});
      const res=r.result||{};
      const imported=res.imported||[],existing=res.existing||[],errors=res.errors||[];
      const out=document.getElementById('destImportResult');
      if(out) out.textContent=imported.length+' مقصد اضافه شد'+
        (existing.length?' | '+existing.length+' از قبل بود':'')+
        (errors.length?' | '+errors.length+' خط نامعتبر → '+errors.slice(0,5).map(function(e){return 'خط '+e.line+': '+e.error;}).join(' ؛ '):'');
      form.reset();
      toast(imported.length?(imported.length+' مقصد اضافه شد'):'مقصد جدیدی اضافه نشد',imported.length?'ok':(errors.length?'bad':'warn'));
    }else if(kind==='bot-admin-add'){
      if(!val('account_id')){toast('اول ربات را انتخاب کن','warn');return;}
      await post('/api/console/bot-admin-add',{account_id:Number(val('account_id')),telegram_user_id:val('telegram_user_id')});
      form.reset();toast('مدیر اضافه شد','ok');
    }else if(kind==='bot-add'){
      await post('/api/console/add-bot',{name:val('name'),token:val('token')});
      form.reset();toast('ربات افزوده شد','ok');
    }else if(kind==='cred-add'){
      await post('/api/console/api-credential',{label:val('label'),api_id:Number(val('api_id')),api_hash:val('api_hash')});
      form.reset();toast('اعتبارنامه ذخیره شد','ok');
    }else if(kind==='tunnel-import'){
      const text=val('text');
      if(!text){toast('حداقل یک لینک تونل پیست کن','warn');return;}
      const r=await post('/api/console/tunnel-import',{text:text});
      const imported=(r.result||{}).imported||[];
      const failed=(r.result||{}).errors||[];
      const out=document.getElementById('tunnelImportResult');
      if(out){
        out.textContent=imported.length+' پروفایل ذخیره شد'+
          (failed.length?(' | '+failed.length+' خط نامعتبر → '+failed.map(function(e){return 'خط '+e.line+': '+e.error;}).join(' ؛ ')):'')
          +(imported.length?' | حالا از جدول «فعال‌سازی» و «اتصال» را بزن.':'');
      }
      form.reset();
      toast(imported.length?(imported.length+' پروفایل تونل ذخیره شد'+(failed.length?('؛ '+failed.length+' خط نامعتبر'):'')):'هیچ لینک معتبری پیدا نشد',imported.length?'ok':'bad');
    }else if(kind==='session-add'){
      const loginPhone=document.querySelector('[data-form="login-start"] [name="phone"]');
      await post('/api/console/session-register',{
        label:val('label'),credential_id:val('credential_id')?Number(val('credential_id')):null,
        tunnel_profile_id:val('tunnel_profile_id')?Number(val('tunnel_profile_id')):null,
        phone:loginPhone?loginPhone.value.trim():''
      });
      form.reset();toast('سشن ثبت شد','ok');
    }else if(kind==='plan-save'){
      await post('/api/console/save-plan',{code:val('code'),name:val('name'),group_limit:Number(val('group_limit')||0),price_toman:Number(val('price_toman')||0)});
      toast('پلن ذخیره شد','ok');
    }else if(kind==='helper-add'){
      await post('/api/console/helper',{telegram_user_id:val('telegram_user_id'),username:val('username'),full_name:val('full_name')});
      form.reset();toast('همکار ثبت شد','ok');
    }else if(kind==='chain-add'){
      await post('/api/console/chain',{customer_id:Number(val('customer_id')),name:val('name'),interval_minutes:Number(val('interval_minutes')||15)});
      form.reset();toast('زنجیره ایجاد شد','ok');
    }else if(kind==='route-add'){
      const r=await post('/api/console/route-create',{
        title:val('title'),source_channel:val('source_channel'),
        publication_type:val('publication_type')||'channel_post',
        customer_id:val('customer_id')?Number(val('customer_id')):null,enabled:true
      });
      const created=r.result||{};
      if(created.id) S.route=Number(created.id);
      form.reset();toast('مسیر ساخته شد; حالا مقصدهای ترکیبی را اضافه کن','ok');
    }else if(kind==='route-destination'){
      const platform=val('platform'),dtype=val('destination_type');
      if(platform!=='instagram'&&dtype==='story'){
        toast('این پلتفرم استوری ندارد؛ برای تلگرام/روبیکا گروه یا کانال انتخاب کن','bad');return;
      }
      const r=await post('/api/console/route-destination-add',{
        route_id:Number(val('route_id')),platform:platform,
        destination_type:dtype,external_id:val('external_id'),
        title:val('title')
      });
      const item=r.result||{};
      S.route=Number(val('route_id'));
      form.reset();
      toast(item.id?'مقصد اضافه شد':'مقصد ثبت شد','ok');
    }else if(kind==='onb-policy'){
      await post('/api/console/onboarding-policy',{
        chat_ref:val('chat_ref'),verifier_account_id:Number(val('verifier_account_id')||0),
        enabled:val('enabled')==='1'
      });
      toast('سیاست کانال اجباری ذخیره شد','ok');
    }else if(kind==='onb-start'){
      await post('/api/console/onboarding-telegram-id',{
        customer_id:Number(val('customer_id')),telegram_user_id:val('telegram_user_id'),
        username:val('username')
      });
      form.reset();toast('شناسهٔ تلگرام ثبت شد','ok');
    }else if(kind==='onb-consent'){
      await post('/api/console/onboarding-consent',{customer_id:Number(val('customer_id'))});
      toast('رضایت صریح ثبت شد','ok');
    }else if(kind==='onb-bot'){
      const slot=Number(val('slot'));
      const r=await post('/api/console/onboarding-bot',{
        customer_id:Number(val('customer_id')),slot:slot,token:val('token')
      });
      form.reset();
      const row=r.result||{};
      const info=(row['slot'+slot]||{});
      toast(info.username?('ربات تأیید شد: @'+info.username+' | وضعیت: '+(row.state_fa||'—')):'ربات بررسی شد','ok');
    }else if(kind==='subbot-create'){
      const r=await post('/api/console/sub-bot-create',{name:val('name'),token:val('token')});
      form.reset();
      toast(r.result&&r.result.ok?'ربات ساخته و موتور پاسخ‌گویی روشن شد':'ربات ذخیره شد؛ تلگرام: '+((r.result||{}).error||'خطا'),r.result&&r.result.ok?'ok':'warn');
    }else if(kind==='subbot-save'){
      let menus;
      try{menus=JSON.parse(val('menus')||'[]');}
      catch(err){throw new Error('JSON منوها معتبر نیست.');}
      const commands=val('commands').split(/\\r?\\n/).filter(function(line){return line.trim();}).map(function(line){
        const parts=line.split('|');
        return {command:(parts[0]||'').trim(),description:(parts[1]||'').trim()};
      });
      const r=await post('/api/console/sub-bot-save',{
        account_id:Number(val('account_id')),
        config:{welcome:val('welcome'),commands:commands,menus:menus,buttons:(S.subbot&&S.subbot.buttons)||[]}
      });
      toast(r.result&&r.result.ok?'منو ذخیره و روی تلگرام اعمال شد':'ذخیره شد؛ اعمال تلگرام: '+((r.result||{}).error||'خطا'),r.result&&r.result.ok?'ok':'warn');
    }else if(kind==='subbot-button'){
      if(!S.subbot){toast('اول یک ربات را برای ویرایش باز کنید.','warn');return;}
      const label=val('label');
      if(!label){toast('متن دکمه را وارد کنید.','warn');return;}
      S.subbot.buttons.push({
        id:'btn_'+(Date.now()%100000000),
        label:label,
        keyboard:val('keyboard')||'inline',
        menu:val('menu')||'main',
        action:val('action')||'text',
        target:val('target'),
        response:val('response')
      });
      form.reset();
      form.elements.namedItem('menu').value='main';
      renderSubButtons();
      toast('دکمه به ویرایشگر اضافه شد؛ برای اعمال، «ذخیره» را بزنید.','ok');
      return;
    }else if(kind==='quota-save'){
      const enabled=form.elements.namedItem('enabled');
      await post('/api/console/daily-quota',{customer_id:Number(val('customer_id')),quota:Number(val('daily_limit')||0),enabled:!!(enabled&&enabled.checked)});
      toast('سهمیه ذخیره شد','ok');
    }else if(kind==='quota-credit'){
      await post('/api/console/credits',{customer_id:Number(val('customer_id')),delta:Number(val('delta')||0),reason:val('reason')||'کنسول'});
      toast('اعتبار اعمال شد','ok');
    }else if(kind==='login-start'){
      if(submitter&&submitter.dataset.login==='code'){
        await post('/api/login/code',{code:val('code')});
        toast('کد ارسال شد','ok');
      }else if(submitter&&submitter.dataset.login==='password'){
        await post('/api/login/code',{password:val('password')});
        toast('رمز ارسال شد','ok');
      }else{
        const r=await post('/api/login/start',{phone:val('phone')});
        toast('کد ورود ارسال شد: '+(r.state||''),'ok');
      }
    }
    await refresh();
  });
});

document.addEventListener('input',function(e){
  const input=e.target.closest('input[type=search][data-search]');
  if(!input) return;
  const body=document.getElementById(input.dataset.search);
  if(!body) return;
  const q=input.value.trim().toLowerCase();
  Array.prototype.forEach.call(body.rows,function(row){
    row.style.display=row.textContent.toLowerCase().indexOf(q)>=0?'':'none';
  });
});

S.aiHistory=[];
function aiBubble(role,text,actions){
  const log=document.getElementById('aiChatLog'); if(!log) return;
  const wrap=document.createElement('div');
  wrap.style.cssText='padding:10px 12px;border-radius:10px;font-size:12px;line-height:1.9;'+
    (role==='user'?'background:rgba(59,130,246,.16);border:1px solid rgba(59,130,246,.4);'
     :'background:rgba(12,23,39,.9);border:1px solid var(--line);');
  const head=document.createElement('b');
  head.textContent=role==='user'?'شما: ':'دستیار: ';
  wrap.appendChild(head);
  const body=document.createElement('span');
  body.textContent=String(text||'');
  wrap.appendChild(body);
  rows(actions).forEach(function(a){
    const line=document.createElement('div');
    line.style.cssText='margin-top:6px;font-size:11px;color:'+(a.ok?'var(--ok)':'var(--bad)');
    line.textContent='⚙ '+(a.summary||a.name||'');
    wrap.appendChild(line);
  });
  log.appendChild(wrap);
  log.scrollTop=log.scrollHeight;
}
function renderAi(d){
  const ai=(d&&d.ai_assistant)||{};
  const state=document.getElementById('aiState');
  if(state){
    state.textContent=(ai.enabled?'روشن':'خاموش')+' · کلید: '+
      (ai.api_key_present?(ai.api_key_masked||'ثبت‌شده'):'ندارد')+' · مدل: '+(ai.model_name||'—');
    state.className='note '+(ai.api_key_present?'ok':'warn');
  }
  const base=document.getElementById('aiBase');
  if(base&&document.activeElement!==base) base.value=ai.base_url||'';
  const model=document.getElementById('aiModel');
  if(model&&document.activeElement!==model) model.value=ai.model_name||'';
  const key=document.getElementById('aiKey');
  if(key) key.placeholder=ai.api_key_present?('ثبت‌شده '+ai.api_key_masked+' — برای تغییر وارد کنید'):'کلید API ثبت نشده است';
}
async function aiSendMessage(){
  const box=document.getElementById('aiMessage');
  const text=box?String(box.value||'').trim():'';
  if(!text){toast('مشکل را بنویس','warn');return;}
  box.value='';
  aiBubble('user',text);
  const btn=document.getElementById('aiSend');
  if(btn){btn.disabled=true;btn.textContent='در حال تحلیل…';}
  try{
    const r=await post('/api/console/ai-chat',{message:text,history:S.aiHistory.slice(-6)});
    const res=r.result||{};
    aiBubble('assistant',res.answer||'(بدون پاسخ)',res.actions||[]);
    S.aiHistory.push({role:'user',content:text});
    S.aiHistory.push({role:'assistant',content:String(res.answer||'')});
    if(rows(res.actions).length) refresh();
  }catch(err){
    aiBubble('assistant','خطا: '+((err&&err.message)?err.message:String(err)));
  }finally{
    if(btn){btn.disabled=false;btn.textContent='ارسال به دستیار';}
  }
}
function initAiPanel(){
  const save=document.getElementById('aiSave');
  const test=document.getElementById('aiTest');
  const send=document.getElementById('aiSend');
  const clear=document.getElementById('aiClear');
  if(save) save.onclick=function(){
    guard(save,async function(){
      const data={
        base_url:(document.getElementById('aiBase')||{}).value||'',
        api_key:(document.getElementById('aiKey')||{}).value||'',
        model_name:(document.getElementById('aiModel')||{}).value||''
      };
      const r=await post('/api/console/ai-save',data);
      const ai=r.result||{};
      const msg=document.getElementById('aiMsg');
      if(msg) msg.textContent='ذخیره شد · مدل: '+(ai.model_name||'—')+' · کلید: '+(ai.api_key_present?'ثبت‌شده':'ندارد');
      const key=document.getElementById('aiKey'); if(key) key.value='';
      toast('تنظیمات هوش مصنوعی ذخیره شد','ok');
      refresh();
    });
  };
  if(test) test.onclick=function(){
    guard(test,async function(){
      const msg=document.getElementById('aiMsg');
      if(msg) msg.textContent='در حال تست اتصال…';
      const r=await post('/api/console/ai-test',{});
      const res=r.result||{};
      if(msg) msg.textContent=res.ok?('✅ اتصال سالم · مدل '+(res.model||'?')+' · '+(res.latency_ms||0)+'ms'):('❌ '+aiErrorText(res));
      toast(res.ok?'اتصال هوش مصنوعی سالم است':'تست اتصال ناموفق',res.ok?'ok':'bad');
    });
  };
  const form=document.querySelector('form[data-form="ai-settings"]');
  if(form&&save) form.addEventListener('submit',function(ev){ev.preventDefault();save.click();});
  if(send) send.onclick=aiSendMessage;
  function aiErrorText(res){
    const code=res.error_code||'';
    if(code==='NETWORK_ERROR') return 'مدل پاسخ نداد (شبکه/تایماوت)؛ تونل و مسیر مستقیم هر دو امتحان شدند. '+(res.error_text||'');
    if(code==='PROXY_UNAVAILABLE') return 'مسیر تونل در دسترس نیست (fail-closed).';
    if(code==='INVALID_API_KEY') return 'کلید API نامعتبر است.';
    if(code==='ENDPOINT_NOT_FOUND') return 'Base URL باید با /v1 تمام شود.';
    if(code==='RATE_LIMITED') return 'سهمیهٔ سرویس پر شده است؛ بعداً امتحان کن.';
    return (code?code+': ':'')+(res.error_text||'ناموفق');
  }
  if(clear) clear.onclick=function(){S.aiHistory=[];const log=document.getElementById('aiChatLog');if(log)log.innerHTML='';};
}

// Global search: narrows the visible table of the active page. It never
// hides a control, only data rows, so an action is never lost off-screen.
function filterPane(query){
  const q=String(query||'').trim().toLowerCase();
  const pane=document.querySelector('.pane.active');
  if(!pane) return;
  pane.querySelectorAll('tbody tr').forEach(function(tr){
    const hit=!q||tr.textContent.toLowerCase().indexOf(q)>=0;
    tr.style.display=hit?'':'none';
  });
}
document.addEventListener('click',function(e){
  if(!e.target||!e.target.closest) return;
  const group=e.target.closest('.nav button.grp');
  if(group&&group.dataset.first) showPane(group.dataset.first);
});
document.addEventListener('keydown',function(e){
  const box=document.getElementById('globalSearch');
  if(!box) return;
  if((e.ctrlKey||e.metaKey)&&String(e.key).toLowerCase()==='k'){
    e.preventDefault();box.focus();box.select();return;
  }
  if(e.key==='Escape'&&document.activeElement===box){box.value='';filterPane('');}
});
(function initSearch(){
  const box=document.getElementById('globalSearch');
  if(!box) return;
  box.addEventListener('input',function(){filterPane(box.value);});
})();
// In-page links ("مدیریت صف") and a pasted deep link both land on the page.
window.addEventListener('hashchange',function(){
  const name=(location.hash||'#overview').slice(1);
  if(name&&PANE_TITLES[name]&&name!==S.pane) showPane(name);
});

(function boot(){
  // Unique window-title marker: the desktop launcher uses it to focus the
  // already-open window instead of exiting silently, and to detect a close.
  document.title=document.title+' [MPP-App '+(location.port||'')+']';
  initAiPanel();
  showPane((location.hash||'#overview').slice(1));
  refresh();
  setInterval(refresh,8000);
  setInterval(function(){
    const clock=document.getElementById('lastUpdate');
    if(clock&&S.data) clock.title=new Date().toLocaleString('fa-IR');
  },30000);
})();
</script>
</body>
</html>
"""
