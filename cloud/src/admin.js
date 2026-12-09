// The owner's panel, answered by the Worker alone.
//
// Every section here reads from D1 (the mirror the engine pushes) so it keeps
// working while the Windows computer is off. Writes are applied to D1 at once
// so the owner sees the new value, and are also queued as an `admin_command`
// job: the engine applies the same change to its own database when it is back,
// which is what makes a cloud edit survive the next sync. A change that the
// engine has not applied yet is reported as «در صف اعمال».

import { all, nowSeconds, row, run } from "./db.js";
import { enqueueJob, engineState } from "./engine.js";
import { markCloudChange } from "./sync.js";
import { sendText } from "./telegram.js";
import {
  addCoopLink,
  coopHomeView,
  coopLinkView,
  coopStats,
  deleteCoopLink,
  editCoopLink,
  moveCoopLink,
  toggleCoopLink,
} from "./coop.js";

const PAGE = 8;
const MAX_TEXT = 3500;
const STATE_TTL_SECONDS = 900;

const SECTIONS = {
  home: "⚙️ پنل مدیریت",
};

function configOf(bot) {
  try {
    const value = JSON.parse((bot && bot.config_json) || "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

export function adminIds(bot) {
  const config = configOf(bot);
  const raw = config.admin_ids;
  return Array.isArray(raw) ? raw.map((value) => String(value)) : [];
}

export function isAdmin(bot, userId) {
  if (!userId) return false;
  if (!configOf(bot).manager) return false;
  return adminIds(bot).includes(String(userId));
}

function clip(text) {
  const body = String(text || "");
  return body.length > MAX_TEXT ? `${body.slice(0, MAX_TEXT)}\n…` : body;
}

function money(value) {
  return `${Number(value || 0).toLocaleString("en-US")} تومان`;
}

function ageText(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value < 90) return `${Math.round(value)} ثانیه پیش`;
  if (value < 5400) return `${Math.round(value / 60)} دقیقه پیش`;
  if (value < 172800) return `${Math.round(value / 3600)} ساعت پیش`;
  return `${Math.round(value / 86400)} روز پیش`;
}

function engineLine(engine) {
  if (engine.state === "online") return `🟢 آنلاین (${ageText(engine.age)})`;
  if (engine.state === "stale") return `🟡 بی‌خبر (${ageText(engine.age)})`;
  return "🔴 آفلاین — تغییرها صف می‌شوند";
}

async function counts(env) {
  const jobs = await row(
    env,
    `SELECT
       SUM(CASE WHEN state='queued' THEN 1 ELSE 0 END) AS queued,
       SUM(CASE WHEN state='leased' THEN 1 ELSE 0 END) AS leased,
       SUM(CASE WHEN state='done' THEN 1 ELSE 0 END) AS done,
       SUM(CASE WHEN state='failed' THEN 1 ELSE 0 END) AS failed
     FROM jobs`,
  );
  const customers = await row(env, "SELECT COUNT(*) AS n FROM customers", []);
  const bots = await row(env, "SELECT COUNT(*) AS n FROM bots WHERE enabled=1", []);
  return {
    queued: Number((jobs && jobs.queued) || 0),
    leased: Number((jobs && jobs.leased) || 0),
    done: Number((jobs && jobs.done) || 0),
    failed: Number((jobs && jobs.failed) || 0),
    customers: Number((customers && customers.n) || 0),
    bots: Number((bots && bots.n) || 0),
  };
}

function homeRows() {
  return [
    [
      { text: "📊 وضعیت", callback_data: "adm:st" },
      { text: "📥 صف", callback_data: "adm:q:0" },
    ],
    [
      { text: "👥 مشتری‌ها", callback_data: "adm:cu:0" },
      { text: "📦 تعرفه‌ها", callback_data: "adm:pl" },
    ],
    [
      { text: "💳 پرداخت", callback_data: "adm:pay" },
      { text: "🧾 تأییدها", callback_data: "adm:rv" },
    ],
    [
      { text: "🔗 لینک ربات‌ها", callback_data: "adm:lk" },
      { text: "🎯 مقاصد", callback_data: "adm:ds" },
    ],
    [{ text: "🤝 لینک‌های همکاری", callback_data: "adm:cl" }],
    [{ text: "✖️ بستن", callback_data: "adm:close" }],
  ];
}

export async function homeView(env) {
  const engine = await engineState(env);
  const stat = await counts(env);
  const coop = await coopStats(env);
  const lines = [
    SECTIONS.home,
    "",
    `وضعیت سیستم پردازش: ${engineLine(engine)}`,
    `صف ابر: ${stat.queued} در انتظار | ${stat.failed} ناموفق`,
    `مشتری‌ها: ${stat.customers} | ربات‌های فعال: ${stat.bots}`,
    `لینک همکاری آزاد: ${coop.free} از ${coop.total}`,
    "",
    "همهٔ این بخش‌ها از ابر پاسخ می‌گیرند؛ کامپیوتر لازم نیست.",
  ];
  return { text: lines.join("\n"), markup: { inline_keyboard: homeRows() } };
}

async function statusView(env) {
  const engine = await engineState(env);
  const stat = await counts(env);
  const incidents = await all(
    env,
    "SELECT at, kind, detail FROM incidents ORDER BY id DESC LIMIT 5",
  );
  const lines = [
    "📊 وضعیت سامانه",
    "",
    `سیستم پردازش: ${engineLine(engine)}`,
    `نسخهٔ موتور: ${(engine.engine && engine.engine.version) || "—"}`,
    `آخرین ضربان: ${engine.engine ? ageText(engine.age) : "—"}`,
    `صف: ${stat.queued} در انتظار | ${stat.leased} در پردازش | ${stat.failed} ناموفق`,
    `کارهای تمام‌شده: ${stat.done}`,
  ];
  if (incidents.length) {
    lines.push("", "آخرین رخدادها:");
    for (const item of incidents) {
      lines.push(`• ${String(item.kind)} — ${String(item.detail || "").slice(0, 80)}`);
    }
  }
  return {
    text: clip(lines.join("\n")),
    markup: { inline_keyboard: [[{ text: "🔙 پنل", callback_data: "adm:home" }]] },
  };
}

// ------------------------------------------------------------------ customers

async function customersView(env, offset) {
  const stat = await counts(env);
  const rows = await all(
    env,
    `SELECT telegram_user_id, code, display_name, status, plan_code, balance,
            group_limit, daily_used, daily_limit
       FROM customers ORDER BY code ASC LIMIT ? OFFSET ?`,
    [PAGE + 1, offset],
  );
  const lines = ["👥 مشتری‌ها", `مجموع: ${stat.customers}`, ""];
  if (!rows.length) {
    lines.push("هنوز مشتری‌ای در ابر نیست. با اولین همگام‌سازی موتور پر می‌شود.");
  }
  const keyboard = [];
  for (const item of rows.slice(0, PAGE)) {
    const who = item.display_name || item.code || item.telegram_user_id;
    const flag = item.status === "active" ? "🟢" : "🔴";
    lines.push(
      `${flag} ${who} | ${item.plan_code || "بدون پلن"} | ${money(item.balance)}`,
    );
    keyboard.push([
      {
        text: `${flag} ${who}`.slice(0, 60),
        callback_data: `adm:cu1:${item.telegram_user_id}`,
      },
    ]);
  }
  const nav = [];
  if (offset > 0) nav.push({ text: "◀️ قبلی", callback_data: `adm:cu:${Math.max(0, offset - PAGE)}` });
  if (rows.length > PAGE) nav.push({ text: "بعدی ▶️", callback_data: `adm:cu:${offset + PAGE}` });
  if (nav.length) keyboard.push(nav);
  keyboard.push([{ text: "🔙 پنل", callback_data: "adm:home" }]);
  return { text: clip(lines.join("\n")), markup: { inline_keyboard: keyboard } };
}

async function customerView(env, telegramUserId) {
  const item = await row(
    env,
    `SELECT telegram_user_id, code, display_name, status, plan_code, balance,
            group_limit, daily_used, daily_limit, updated_at
       FROM customers WHERE telegram_user_id=?`,
    [String(telegramUserId)],
  );
  if (!item) {
    return {
      text: "⛔️ این مشتری در ابر نیست.",
      markup: { inline_keyboard: [[{ text: "🔙 مشتری‌ها", callback_data: "adm:cu:0" }]] },
    };
  }
  const lines = [
    `👤 ${item.display_name || item.code}`,
    "",
    `کد: ${item.code || "—"}`,
    `تلگرام: ${item.telegram_user_id}`,
    `وضعیت: ${item.status || "—"}`,
    `پلن: ${item.plan_code || "—"}`,
    `اعتبار: ${money(item.balance)}`,
    `سقف گروه: ${item.group_limit || "بی‌سقف"}`,
    `سهمیهٔ امروز: ${item.daily_used || 0} از ${item.daily_limit || "بی‌سقف"}`,
    `آخرین همگام‌سازی: ${ageText(nowSeconds() - Number(item.updated_at || 0))}`,
  ];
  const active = item.status === "active";
  const keyboard = [
    [
      {
        text: active ? "🛑 تعلیق" : "✅ فعال‌سازی",
        callback_data: `adm:cs:${item.telegram_user_id}:${active ? "suspended" : "active"}`,
      },
    ],
    [
      { text: "➕ ۷ روز", callback_data: `adm:cx:${item.telegram_user_id}:7` },
      { text: "➕ ۳۰ روز", callback_data: `adm:cx:${item.telegram_user_id}:30` },
      { text: "➕ ۹۰ روز", callback_data: `adm:cx:${item.telegram_user_id}:90` },
    ],
    [{ text: "🔙 مشتری‌ها", callback_data: "adm:cu:0" }],
  ];
  return { text: lines.join("\n"), markup: { inline_keyboard: keyboard } };
}

async function queueCommand(env, bot, action, payload) {
  const jobId = await enqueueJob(env, {
    kind: "admin_command",
    botKey: bot.bot_key,
    accountId: bot.account_id,
    payload: { action, ...payload },
  });
  return jobId;
}

function appliedNote(engine, jobId) {
  if (engine.state === "online") {
    return `✅ ثبت شد و در صف اعمال روی سیستم پردازش است.\nشناسهٔ کار: ${jobId.slice(0, 8)}`;
  }
  return (
    "🗂 تغییر در ابر ثبت و برای اعمال صف شد؛ همین که سیستم پردازش آنلاین شود " +
    `اعمال می‌شود.\nشناسهٔ کار: ${jobId.slice(0, 8)}`
  );
}

// --------------------------------------------------------------------- plans

async function plansView(env) {
  const plans = await all(
    env,
    `SELECT code, name, price_toman, group_limit, duration_days, active
       FROM plans ORDER BY sort ASC, code ASC`,
  );
  const lines = ["📦 تعرفه‌ها", ""];
  const keyboard = [];
  if (!plans.length) lines.push("تعرفه‌ای در ابر نیست.");
  for (const plan of plans.slice(0, 12)) {
    lines.push(
      `${plan.active ? "🟢" : "🔴"} ${plan.name} | ${money(plan.price_toman)} | ` +
        `${plan.duration_days || 0} روز | سقف ${plan.group_limit || "بی‌سقف"}`,
    );
    keyboard.push([{ text: `✏️ ${plan.name}`.slice(0, 60), callback_data: `adm:pl1:${plan.code}` }]);
  }
  keyboard.push([{ text: "🔙 پنل", callback_data: "adm:home" }]);
  return { text: clip(lines.join("\n")), markup: { inline_keyboard: keyboard } };
}

async function planView(env, code) {
  const plan = await row(
    env,
    `SELECT code, name, price_toman, group_limit, duration_days, active
       FROM plans WHERE code=?`,
    [String(code)],
  );
  if (!plan) {
    return {
      text: "⛔️ این تعرفه پیدا نشد.",
      markup: { inline_keyboard: [[{ text: "🔙 تعرفه‌ها", callback_data: "adm:pl" }]] },
    };
  }
  const text = [
    `📦 ${plan.name}`,
    "",
    `کد: ${plan.code}`,
    `قیمت: ${money(plan.price_toman)}`,
    `مدت: ${plan.duration_days || 0} روز`,
    `سقف گروه: ${plan.group_limit || "بی‌سقف"}`,
    `وضعیت: ${plan.active ? "فعال" : "غیرفعال"}`,
  ].join("\n");
  return {
    text,
    markup: {
      inline_keyboard: [
        [
          {
            text: plan.active ? "🛑 غیرفعال کن" : "✅ فعال کن",
            callback_data: `adm:pl:t:${plan.code}`,
          },
        ],
        [
          { text: "💰 قیمت", callback_data: `adm:pl:p:${plan.code}` },
          { text: "📅 مدت", callback_data: `adm:pl:d:${plan.code}` },
        ],
        [{ text: "🔙 تعرفه‌ها", callback_data: "adm:pl" }],
      ],
    },
  };
}

// ------------------------------------------------------------------ payments

async function paymentsView(env) {
  const item = await row(
    env,
    "SELECT card_number, card_owner, instructions, support_url, configured FROM payments WHERE id=1",
  );
  const text = [
    "💳 تنظیمات پرداخت",
    "",
    `شمارهٔ کارت: ${item && item.card_number ? item.card_number : "—"}`,
    `صاحب حساب: ${(item && item.card_owner) || "—"}`,
    `راهنما: ${(item && item.instructions) || "—"}`,
    `پشتیبانی: ${(item && item.support_url) || "—"}`,
    `وضعیت: ${item && item.configured ? "تنظیم‌شده" : "تنظیم‌نشده"}`,
  ].join("\n");
  return {
    text: clip(text),
    markup: {
      inline_keyboard: [
        [{ text: "✏️ ویرایش کارت", callback_data: "adm:pay:edit" }],
        [{ text: "🔙 پنل", callback_data: "adm:home" }],
      ],
    },
  };
}

// --------------------------------------------------------------------- queue

async function queueView(env, offset) {
  const rows = await all(
    env,
    `SELECT job_id, kind, state, attempts, error, created_at, updated_at
       FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?`,
    [PAGE + 1, offset],
  );
  const stat = await counts(env);
  const lines = [
    "📥 صف ابر",
    `${stat.queued} در انتظار | ${stat.leased} در پردازش | ${stat.failed} ناموفق`,
    "",
  ];
  const keyboard = [];
  if (!rows.length) lines.push("صف خالی است.");
  for (const job of rows.slice(0, PAGE)) {
    lines.push(
      `• ${job.kind} | ${job.state} | تلاش ${job.attempts || 0}` +
        (job.error ? `\n   ${String(job.error).slice(0, 70)}` : ""),
    );
    if (job.state === "failed") {
      keyboard.push([
        {
          text: `♻️ تلاش دوبارهٔ ${String(job.kind).slice(0, 12)}`.slice(0, 60),
          callback_data: `adm:qr:${job.job_id}`,
        },
      ]);
    } else if (job.state === "queued") {
      keyboard.push([
        {
          text: `🗑 حذف از صف ${String(job.kind).slice(0, 12)}`.slice(0, 60),
          callback_data: `adm:qd:${job.job_id}`,
        },
      ]);
    }
  }
  const nav = [];
  if (offset > 0) nav.push({ text: "◀️ قبلی", callback_data: `adm:q:${Math.max(0, offset - PAGE)}` });
  if (rows.length > PAGE) nav.push({ text: "بعدی ▶️", callback_data: `adm:q:${offset + PAGE}` });
  if (nav.length) keyboard.push(nav);
  keyboard.push([{ text: "🔙 پنل", callback_data: "adm:home" }]);
  return { text: clip(lines.join("\n")), markup: { inline_keyboard: keyboard } };
}

// ----------------------------------------------------------------- approvals

async function approvalsView(env) {
  const rows = await all(
    env,
    `SELECT job_id, state, payload, created_at FROM jobs
      WHERE kind='bot_update' AND state IN ('queued','failed') AND payload LIKE '%"photo"%'
      ORDER BY created_at DESC LIMIT 6`,
  );
  const lines = ["🧾 رسیدهای منتظر بررسی", ""];
  const keyboard = [];
  if (!rows.length) {
    lines.push("رسید منتظری در ابر نیست.");
  }
  for (const job of rows) {
    let payload = {};
    try {
      payload = JSON.parse(job.payload || "{}");
    } catch {
      payload = {};
    }
    const message = (payload.update && payload.update.message) || {};
    const from = message.from || {};
    const who = [from.first_name, from.last_name].filter(Boolean).join(" ") || "—";
    lines.push(
      `• ${who} | ${payload.plan_code || "بدون پلن"} | ${money(payload.plan_amount)} | ${job.state}`,
    );
    keyboard.push([
      { text: `✅ تأیید ${who.slice(0, 14)}`.slice(0, 60), callback_data: `adm:ra:${job.job_id}` },
      { text: `❌ رد ${who.slice(0, 14)}`.slice(0, 60), callback_data: `adm:rr:${job.job_id}` },
    ]);
  }
  keyboard.push([{ text: "🔙 پنل", callback_data: "adm:home" }]);
  return { text: clip(lines.join("\n")), markup: { inline_keyboard: keyboard } };
}

// --------------------------------------------------------------------- links

async function linksView(env) {
  const bots = await all(
    env,
    "SELECT username, account_id, enabled FROM bots WHERE enabled=1 ORDER BY account_id ASC",
  );
  const lines = ["🔗 لینک ربات‌ها", ""];
  const keyboard = [];
  if (!bots.length) lines.push("رباتی در ابر نیست.");
  for (const bot of bots) {
    if (!bot.username) continue;
    const username = String(bot.username).replace(/^@/, "");
    lines.push(`• #${bot.account_id} — @${username}\n   https://t.me/${username}`);
    keyboard.push([
      { text: `↗️ @${username}`.slice(0, 60), url: `https://t.me/${username}` },
    ]);
  }
  keyboard.push([{ text: "🔙 پنل", callback_data: "adm:home" }]);
  return { text: clip(lines.join("\n")), markup: { inline_keyboard: keyboard } };
}

// ---------------------------------------------------------------- destinations

async function destinationsView(env) {
  const jobs = await row(
    env,
    "SELECT COUNT(*) AS n FROM jobs WHERE kind='channel_post' AND state='queued'",
  );
  const text = [
    "🎯 مقاصد",
    "",
    "آیدی و عنوان گروه‌های مقصد عمداً در ابر نگه داشته نمی‌شوند",
    "(ADR: هیچ chat_id مقصدی به D1 نمی‌رود).",
    "",
    `پست‌های کانال در انتظار: ${Number((jobs && jobs.n) || 0)}`,
    "این پست‌ها در صف ابر می‌مانند و پس از روشن شدن سیستم پردازش فوروارد می‌شوند.",
    "",
    "مدیریت تک‌تک مقاصد (افزودن/غیرفعال‌کردن) فقط روی سیستم پردازش ممکن است.",
  ].join("\n");
  return {
    text,
    markup: {
      inline_keyboard: [
        [{ text: "📥 صف ابر", callback_data: "adm:q:0" }],
        [{ text: "🔙 پنل", callback_data: "adm:home" }],
      ],
    },
  };
}

// ------------------------------------------------------------------ FSM state

async function getState(env, userId) {
  const item = await row(
    env,
    "SELECT step, payload, updated_at FROM admin_state WHERE telegram_user_id=?",
    [String(userId)],
  );
  if (!item) return null;
  if (nowSeconds() - Number(item.updated_at || 0) > STATE_TTL_SECONDS) return null;
  let payload = {};
  try {
    payload = JSON.parse(item.payload || "{}");
  } catch {
    payload = {};
  }
  return { step: String(item.step || ""), payload };
}

async function setState(env, userId, botKey, step, payload) {
  await run(
    env,
    `INSERT INTO admin_state (telegram_user_id, bot_key, step, payload, updated_at)
     VALUES (?, ?, ?, ?, ?)
     ON CONFLICT(telegram_user_id) DO UPDATE SET
       bot_key=excluded.bot_key, step=excluded.step,
       payload=excluded.payload, updated_at=excluded.updated_at`,
    [String(userId), String(botKey || ""), String(step || ""), JSON.stringify(payload || {}), nowSeconds()],
  );
}

async function clearState(env, userId) {
  await run(env, "DELETE FROM admin_state WHERE telegram_user_id=?", [String(userId)]);
}

// ------------------------------------------------------------------- routing

/**
 * Answers one admin callback. Returns true when it was handled here, so the
 * caller never forwards an owner tap to the (possibly sleeping) engine.
 */
export async function handleAdminCallback(env, bot, callback) {
  const userId = String(callback.from && callback.from.id);
  if (!isAdmin(bot, userId)) return false;
  const data = String(callback.data || "");
  if (!data.startsWith("adm:")) return false;
  const chatId =
    callback.message && callback.message.chat ? callback.message.chat.id : null;
  if (chatId == null) return true;
  const action = data.slice(4);
  const parts = action.split(":");
  const head = parts[0];
  const engine = await engineState(env);

  const show = async (view) => {
    await sendText(env, bot, chatId, view.text, view.markup);
    return true;
  };

  if (head === "close") {
    await sendText(env, bot, chatId, "پنل بسته شد. برای باز کردن: /start");
    return true;
  }
  if (head === "home") return show(await homeView(env));
  if (head === "st") return show(await statusView(env));
  if (head === "lk") return show(await linksView(env));
  if (head === "cl") return show(await coopHomeView(env));
  if (head === "cl1") return show(await coopLinkView(env, parts[1]));
  if (head === "cla") {
    await setState(env, userId, bot.bot_key, "coop_add", {});
    await sendText(
      env,
      bot,
      chatId,
      "🔗 لینک را بفرست — لینک دعوت گروه یا لینک افزودن ربات هر دو قبول است.\n" +
        "نمونه: https://t.me/+AbCdEf یا t.me/mybot?startgroup=1",
      { inline_keyboard: [[{ text: "🔙 انصراف", callback_data: "adm:cl" }]] },
    );
    return true;
  }
  if (head === "clt") {
    await toggleCoopLink(env, parts[1]);
    return show(await coopLinkView(env, parts[1]));
  }
  if (head === "cle") {
    await setState(env, userId, bot.bot_key, "coop_edit", { id: Number(parts[1]) || 0 });
    await sendText(env, bot, chatId, "✏️ لینک تازهٔ همین مورد را بفرست.", {
      inline_keyboard: [[{ text: "🔙 انصراف", callback_data: `adm:cl1:${parts[1]}` }]],
    });
    return true;
  }
  if (head === "cld") {
    return show({
      text: `🗑 لینک #${parts[1]} حذف شود؟ اگر به کسی تحویل شده باشد، کاربر همان لینک را در چت خود دارد.`,
      markup: {
        inline_keyboard: [
          [{ text: "🗑 بله، حذف کن", callback_data: `adm:clD:${parts[1]}` }],
          [{ text: "❌ انصراف", callback_data: `adm:cl1:${parts[1]}` }],
        ],
      },
    });
  }
  if (head === "clD") {
    await deleteCoopLink(env, parts[1]);
    return show(await coopHomeView(env));
  }
  if (head === "clm") {
    await moveCoopLink(env, parts[1], parts[2]);
    return show(await coopLinkView(env, parts[1]));
  }
  if (head === "ds") return show(await destinationsView(env));
  if (head === "rv") return show(await approvalsView(env));
  if (head === "pay") {
    if (parts[1] === "edit") {
      await setState(env, userId, bot.bot_key, "payments", {});
      await sendText(
        env,
        bot,
        chatId,
        "✏️ شمارهٔ کارت | نام صاحب حساب | راهنما\nاطلاعات تازه را در یک پیام با جداکنندهٔ «|» بفرست.",
        { inline_keyboard: [[{ text: "🔙 انصراف", callback_data: "adm:pay" }]] },
      );
      return true;
    }
    return show(await paymentsView(env));
  }

  if (head === "cu") {
    return show(await customersView(env, Number(parts[1]) || 0));
  }
  if (head === "cu1") {
    await clearState(env, userId);
    return show(await customerView(env, parts[1]));
  }
  if (head === "cs") {
    const [, telegramUserId, status] = parts;
    await run(env, "UPDATE customers SET status=?, updated_at=? WHERE telegram_user_id=?", [
      String(status),
      nowSeconds(),
      String(telegramUserId),
    ]);
    const jobId = await queueCommand(env, bot, "customer_status", {
      telegram_user_id: String(telegramUserId),
      status: String(status),
    });
    await sendText(env, bot, chatId, appliedNote(engine, jobId), {
      inline_keyboard: [[{ text: "👤 مشتری", callback_data: `adm:cu1:${telegramUserId}` }]],
    });
    return true;
  }
  if (head === "cx") {
    const [, telegramUserId, rawDays] = parts;
    const days = Number(rawDays) || 0;
    const jobId = await queueCommand(env, bot, "customer_extend", {
      telegram_user_id: String(telegramUserId),
      days,
    });
    await sendText(env, bot, chatId, appliedNote(engine, jobId), {
      inline_keyboard: [[{ text: "👤 مشتری", callback_data: `adm:cu1:${telegramUserId}` }]],
    });
    return true;
  }

  if (head === "pl") {
    if (parts[1] === undefined) return show(await plansView(env));
    if (parts[1] === "1") return show(await planView(env, parts[2]));
    if (parts[1] === "t") {
      const plan = await row(env, "SELECT code, active FROM plans WHERE code=?", [parts[2]]);
      if (!plan) {
        await sendText(env, bot, chatId, "⛔️ این تعرفه پیدا نشد.");
        return true;
      }
      const next = Number(plan.active) ? 0 : 1;
      await run(env, "UPDATE plans SET active=? WHERE code=?", [next, plan.code]);
      // Block the next sync from writing the old local table back (K-074).
      await markCloudChange(env, "plans");
      const jobId = await queueCommand(env, bot, "plan_save", {
        code: plan.code,
        active: Boolean(next),
      });
      await sendText(env, bot, chatId, appliedNote(engine, jobId), {
        inline_keyboard: [[{ text: "📦 تعرفه", callback_data: `adm:pl1:${plan.code}` }]],
      });
      return true;
    }
    if (parts[1] === "p" || parts[1] === "d") {
      const field = parts[1] === "p" ? "price" : "days";
      await setState(env, userId, bot.bot_key, `plan_${field}`, { code: parts[2] });
      await sendText(
        env,
        bot,
        chatId,
        field === "price"
          ? "💰 قیمت جدید را فقط به عدد (تومان) بفرست."
          : "📅 مدت اعتبار جدید را به روز بفرست.",
        { inline_keyboard: [[{ text: "🔙 انصراف", callback_data: `adm:pl1:${parts[2]}` }]] },
      );
      return true;
    }
  }

  if (head === "qr") {
      const jobId = parts[1];
      await run(
        env,
        "UPDATE jobs SET state='queued', lease_until=0, error=NULL, updated_at=? WHERE job_id=? AND state='failed'",
        [nowSeconds(), jobId],
      );
      await sendText(env, bot, chatId, "♻️ کار دوباره در صف قرار گرفت.", {
        inline_keyboard: [[{ text: "📥 صف", callback_data: "adm:q:0" }]],
      });
      return true;
  }

  if (head === "qd") {
      await run(
        env,
        "UPDATE jobs SET state='failed', error='DROPPED_BY_ADMIN', lease_until=0, updated_at=? WHERE job_id=? AND state='queued'",
        [nowSeconds(), parts[1]],
      );
      await sendText(env, bot, chatId, "🗑 کار از صف حذف شد.", {
        inline_keyboard: [[{ text: "📥 صف", callback_data: "adm:q:0" }]],
      });
      return true;
  }

  if (head === "q") {
    return show(await queueView(env, Number(parts[1]) || 0));
  }

  if (head === "ra" || head === "rr") {
    const jobId = parts[1];
    const job = await row(env, "SELECT job_id, payload FROM jobs WHERE job_id=?", [jobId]);
    if (!job) {
      await sendText(env, bot, chatId, "⛔️ این رسید پیدا نشد.");
      return true;
    }
    let payload = {};
    try {
      payload = JSON.parse(job.payload || "{}");
    } catch {
      payload = {};
    }
    const message = (payload.update && payload.update.message) || {};
    const telegramUserId = String((message.from && message.from.id) || "");
    if (!telegramUserId) {
      await sendText(env, bot, chatId, "⛔️ شناسهٔ تلگرام این رسید در ابر نیست.");
      return true;
    }
    const commandId = await queueCommand(env, bot, "receipt_decide", {
      telegram_user_id: telegramUserId,
      plan_code: String(payload.plan_code || ""),
      approve: head === "ra",
    });
    if (head === "ra") {
      await sendText(
        env,
        bot,
        chatId,
        "✅ تصمیم تأیید ثبت شد و برای اعمال روی سیستم پردازش صف شد.\n" +
          `شناسهٔ کار: ${commandId.slice(0, 8)}\n` +
          "فعال‌سازی نهایی و پیام به مشتری همان‌جا انجام می‌شود.",
        { inline_keyboard: [[{ text: "🧾 تأییدها", callback_data: "adm:rv" }]] },
      );
    } else {
      await sendText(
        env,
        bot,
        chatId,
        "❌ تصمیم رد ثبت و صف شد.\n" + `شناسهٔ کار: ${commandId.slice(0, 8)}`,
        { inline_keyboard: [[{ text: "🧾 تأییدها", callback_data: "adm:rv" }]] },
      );
    }
    return true;
  }

  await sendText(env, bot, chatId, "این گزینه در پنل ابری نیست.", {
    inline_keyboard: [[{ text: "🔙 پنل", callback_data: "adm:home" }]],
  });
  return true;
}

/** A manager-bot `/start` from an owner: the hub opens at the edge. */
export async function handleAdminStart(env, bot, chatId, userId) {
  if (!isAdmin(bot, userId)) return false;
  const view = await homeView(env);
  await sendText(env, bot, chatId, view.text, view.markup);
  return true;
}

/**
 * Free text from an owner answering a prompt (card number, price, days).
 * Returns true when a pending step consumed the message.
 */
export async function handleAdminText(env, bot, message) {
  const userId = String((message.from && message.from.id) || "");
  if (!isAdmin(bot, userId)) return false;
  const chatId = message.chat && message.chat.id;
  const text = String(message.text || "").trim();
  if (chatId == null || !text || text.startsWith("/")) return false;
  const state = await getState(env, userId);
  if (!state || !state.step) return false;
  const engine = await engineState(env);

  if (state.step === "coop_add" || state.step === "coop_edit") {
    const editing = state.step === "coop_edit";
    const result = editing
      ? await editCoopLink(env, state.payload && state.payload.id, text)
      : await addCoopLink(env, text);
    if (!result.ok) {
      await sendText(env, bot, chatId, `⛔️ ${result.reason}`, {
        inline_keyboard: [[{ text: "🔙 لینک‌ها", callback_data: "adm:cl" }]],
      });
      return true;
    }
    await clearState(env, userId);
    await sendText(
      env,
      bot,
      chatId,
      editing
        ? `✅ لینک ویرایش شد:\n${result.url}`
        : `✅ لینک اضافه شد:\n${result.url}`,
      { inline_keyboard: [[{ text: "🔗 لینک‌های همکاری", callback_data: "adm:cl" }]] },
    );
    return true;
  }

  if (state.step === "payments") {
    const fields = text.split("|").map((part) => part.trim());
    if (fields.length < 2 || !fields[0]) {
      await sendText(env, bot, chatId, "⛔️ قالب درست نیست: شماره کارت | نام صاحب | راهنما");
      return true;
    }
    const card = {
      card_number: fields[0],
      card_owner: fields[1],
      instructions: fields.length > 2 ? fields[2] : "",
    };
    await run(
      env,
      `INSERT INTO payments (id, card_number, card_owner, instructions, configured, updated_at)
       VALUES (1, ?, ?, ?, 1, ?)
       ON CONFLICT(id) DO UPDATE SET
         card_number=excluded.card_number, card_owner=excluded.card_owner,
         instructions=excluded.instructions, configured=1, updated_at=excluded.updated_at`,
      [card.card_number, card.card_owner, card.instructions, nowSeconds()],
    );
    await markCloudChange(env, "payments");
    await clearState(env, userId);
    const jobId = await queueCommand(env, bot, "payments_save", card);
    await sendText(env, bot, chatId, `✅ کارت ذخیره شد.\n${appliedNote(engine, jobId)}`, {
      inline_keyboard: [[{ text: "💳 پرداخت", callback_data: "adm:pay" }]],
    });
    return true;
  }

  if (state.step === "plan_price" || state.step === "plan_days") {
    const code = String((state.payload && state.payload.code) || "");
    const value = Number(text.replace(/[٬,]/g, ""));
    if (!code || !Number.isInteger(value) || value < 0) {
      await sendText(env, bot, chatId, "⛔️ فقط یک عدد نامنفی بفرست.");
      return true;
    }
    const field = state.step === "plan_price" ? "price_toman" : "duration_days";
    if (field === "price_toman") {
      await run(env, "UPDATE plans SET price_toman=? WHERE code=?", [value, code]);
    } else {
      await run(env, "UPDATE plans SET duration_days=? WHERE code=?", [value, code]);
    }
    await markCloudChange(env, "plans");
    await clearState(env, userId);
    const jobId = await queueCommand(env, bot, "plan_save", { code, [field]: value });
    await sendText(
      env,
      bot,
      chatId,
      `✅ ذخیره شد: ${value.toLocaleString("en-US")}\n${appliedNote(engine, jobId)}`,
      { inline_keyboard: [[{ text: "📦 تعرفه", callback_data: `adm:pl1:${code}` }]] },
    );
    return true;
  }

  return false;
}
