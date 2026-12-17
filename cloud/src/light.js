// Light, computer-independent answers (a few Bot API calls, no long work).
// Anything that needs the local database, MTProto, media or the AI assistant is
// turned into a durable job and answered by the Windows engine.

import { all, first, nowSeconds, row, run } from "./db.js";
import { sendText } from "./telegram.js";
import { enqueueJob } from "./engine.js";
import { handleAdminCallback, handleAdminStart, handleAdminText } from "./admin.js";
import { COOP_CALLBACKS, COOP_TEXTS, deliverCoopLink } from "./coop.js";

const SUPPORT_FALLBACK = "https://t.me/alinaziribot";
const PAY_TTL_SECONDS = 900;

// The edge cannot read the desktop database, so a button it does not own is
// handed to the engine. A user must never tap and see nothing at all.
const OFFLINE_NOTE =
  "⏳ این بخش روی سیستم پردازش اجرا می‌شود و همین حالا آفلاین است؛ به محض آنلاین شدن پاسخ می‌آید.";

function configOf(bot) {
  try {
    const value = JSON.parse(bot.config_json || "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

function stripHtml(text) {
  return String(text || "").replace(/<[^>]+>/g, "");
}

let cachedPayments = null;
let cachedPaymentsAt = 0;

async function paymentsRow(env) {
  const now = nowSeconds();
  if (cachedPayments && now - cachedPaymentsAt < 30) return cachedPayments;
  const item = await row(
    env,
    "SELECT card_number, card_owner, instructions, support_url, configured FROM payments WHERE id=1",
  );
  cachedPayments = item || { configured: 0, card_number: "", card_owner: "", support_url: "" };
  cachedPaymentsAt = now;
  return cachedPayments;
}

function money(value) {
  return `${Number(value || 0).toLocaleString("en-US")} تومان`;
}

async function plansView(env) {
  const payments = await paymentsRow(env);
  const plans = await all(
    env,
    `SELECT code, name, price_toman, group_limit, duration_days
       FROM plans WHERE active=1 ORDER BY sort ASC, code ASC`,
  );
  const lines = ["💎 تعرفه‌ها، اشتراک و خرید", ""];
  const rows = [];
  if (!plans.length) {
    lines.push("فهرست تعرفه‌ها هنوز تنظیم نشده است؛ با پشتیبانی رسمی هماهنگ کن.");
  }
  // Every active tier (16 with the 12-month rows); the old 12-row cut hid the
  // newest plans from the edge price list.
  for (const plan of plans) {
    lines.push(`• ${plan.name}`);
    lines.push(`   ظرفیت گروه: ${plan.group_limit || "—"} | ${money(plan.price_toman)}`);
    rows.push([
      { text: `🛒 ${plan.name}`.slice(0, 64), callback_data: `sb:buy:${plan.code}` },
    ]);
  }
  lines.push("", "🛒 برای خرید، روی همان پلن بزن؛ شمارهٔ کارت و مبلغ نمایش داده می‌شود.");
  rows.push([{ text: "💬 پشتیبانی رسمی", url: payments.support_url || SUPPORT_FALLBACK }]);
  return { text: lines.join("\n"), markup: { inline_keyboard: rows } };
}

async function buyView(env, plan) {
  const payments = await paymentsRow(env);
  const lines = [`💳 خرید ${plan.name}`, ""];
  const configured = Boolean(payments.configured && payments.card_number);
  if (configured) {
    lines.push(
      `مبلغ: ${money(plan.price_toman)}`,
      `شمارهٔ کارت: ${payments.card_number}`,
      `صاحب حساب: ${payments.card_owner}`,
      "",
    );
    if (payments.instructions) lines.push(String(payments.instructions), "");
    lines.push(
      "📸 پس از واریز، تصویر رسید را همین‌جا بفرست.",
      "رسید برای مدیر فرستاده می‌شود و پس از تایید، اشتراک فعال می‌شود.",
    );
  } else {
    lines.push(
      "⚠️ خرید کارت‌به‌کارت هنوز تنظیم نشده است؛ برای هماهنگی با پشتیبانی رسمی در ارتباط باش.",
    );
  }
  const rows = [
    [{ text: "📦 بازگشت به تعرفه‌ها", callback_data: "sb:plans" }],
    [{ text: "💬 پشتیبانی رسمی", url: payments.support_url || SUPPORT_FALLBACK }],
  ];
  return {
    text: lines.join("\n"),
    markup: { inline_keyboard: rows },
    configured,
    card_number: payments.card_number || "",
  };
}

function mainKeyboard(config) {
  const rows = [];
  for (const button of config.buttons || []) {
    if (!button || !button.id || !button.label) continue;
    if (String(button.keyboard || "inline") !== "inline") continue;
    if (button.action === "url" && button.target) {
      rows.push([{ text: String(button.label).slice(0, 64), url: String(button.target) }]);
      continue;
    }
    rows.push([
      { text: String(button.label).slice(0, 64), callback_data: `sb:${button.id}` },
    ]);
  }
  return rows.length ? { inline_keyboard: rows } : null;
}

function menuView(config, menuId) {
  const menu = (config.menus || []).find((item) => item && item.id === menuId);
  if (!menu) return null;
  const rows = [];
  for (const button of config.buttons || []) {
    if (!button || !button.id || !button.menu && !button.parent) continue;
    if (String(button.parent || "") !== String(menuId)) continue;
    if (button.action === "url" && button.target) {
      rows.push([{ text: String(button.label).slice(0, 64), url: String(button.target) }]);
      continue;
    }
    rows.push([
      { text: String(button.label).slice(0, 64), callback_data: `sb:${button.id}` },
    ]);
  }
  return {
    text: `${menu.title || ""}\n${menu.text || ""}`.trim(),
    markup: rows.length ? { inline_keyboard: rows } : null,
  };
}

const DEFAULT_HELP_COMMANDS = [
  { command: "start", description: "باز کردن منوی اصلی" },
  { command: "plans", description: "مشاهدهٔ تعرفه‌ها و خرید اشتراک" },
  { command: "status", description: "وضعیت حساب و اشتراک" },
  { command: "help", description: "راهنما و فهرست دستورها" },
];

// /help used to be only «پشتیبانی رسمی» with a button: a user who asked for
// help got no guide and no command list. This works for the manager bot (no
// brand config) and for every sub-bot (its configured commands).
async function helpView(env, config) {
  const payments = await paymentsRow(env);
  const lines = [
    "📖 راهنمای استفاده و دستورها",
    "",
    "این ربات برای مدیریت اشتراک فوروارد تلگرام است.",
    "",
    "چطور شروع کنم؟",
    "۱) از «💎 مشاهده تعرفه‌ها و خرید اشتراک» یکی از پلن‌ها را انتخاب کن و مبلغ را کارت‌به‌کارت واریز کن.",
    "۲) تصویر رسید را همین‌جا بفرست؛ بعد از تایید مدیر، اشتراک فعال می‌شود.",
    "۳) توکن دو ربات BotFather را در پنل ثبت کن تا با getMe تایید شوند.",
    "۴) ربات را در کانال مبدأ و گروه‌های مقصد ادمین کن و کانال و لینک گروه‌ها را اضافه کن.",
    "۵) وضعیت حساب، سهمیهٔ روزانه و شروع انتشار را از «⚙️ وضعیت حساب و ربات‌های من» ببین.",
    "",
    "دستورها:",
  ];
  const configured = Array.isArray(config.commands) ? config.commands : [];
  const commands = configured.length ? configured : DEFAULT_HELP_COMMANDS;
  for (const item of commands) {
    const name = String((item && item.command) || "").replace(/^\//, "").trim();
    const description = String((item && item.description) || "").trim();
    if (!name) continue;
    lines.push(description ? `/${name} — ${description}` : `/${name}`);
  }
  lines.push("", `پشتیبانی رسمی: ${payments.support_url || SUPPORT_FALLBACK}`);
  const markup = mainKeyboard(config) || {
    inline_keyboard: [
      [{ text: "💎 مشاهده تعرفه‌ها و خرید اشتراک", callback_data: "sb:plans" }],
      [{ text: "💬 پشتیبانی رسمی", url: payments.support_url || SUPPORT_FALLBACK }],
    ],
  };
  return { text: lines.join("\n"), markup };
}

async function customerView(env, telegramUserId) {
  const customer = await row(
    env,
    "SELECT code, status, balance, plan_code, group_limit, daily_limit, daily_used FROM customers WHERE telegram_user_id=?",
    [String(telegramUserId)],
  );
  if (!customer) {
    return (
      "⚙️ وضعیت حساب\n\nحساب تلگرام تو هنوز در سامانه ثبت نشده است.\n" +
      `برای فعال‌سازی اشتراک با پشتیبانی هماهنگ کن:\n${SUPPORT_FALLBACK}`
    );
  }
  return [
    "⚙️ وضعیت حساب",
    "",
    `👤 کد مشتری: ${customer.code || "—"}`,
    `📦 پلن: ${customer.plan_code || "بدون پلن"}`,
    `🎯 سقف گروه: ${customer.group_limit ? `${customer.group_limit} گروه` : "نامحدود"}`,
    `📊 سهمیهٔ امروز: ${customer.daily_limit ? `${customer.daily_used} از ${customer.daily_limit}` : "نامحدود"}`,
    `💳 اعتبار: ${Number(customer.balance || 0).toLocaleString("en-US")}`,
    `وضعیت اشتراک: ${customer.status || "نامشخص"}`,
  ].join("\n");
}

async function armPlan(env, botKey, userId, plan) {
  await run(
    env,
    `INSERT INTO armed_plans (bot_key, user_id, plan_code, amount, armed_at)
     VALUES (?, ?, ?, ?, ?)
     ON CONFLICT(bot_key, user_id) DO UPDATE SET
       plan_code=excluded.plan_code, amount=excluded.amount, armed_at=excluded.armed_at`,
    [botKey, String(userId), String(plan.code), Number(plan.price_toman || 0), nowSeconds()],
  );
}

async function armedPlan(env, botKey, userId, now) {
  const item = await row(
    env,
    "SELECT plan_code, amount, armed_at FROM armed_plans WHERE bot_key=? AND user_id=?",
    [botKey, String(userId)],
  );
  if (!item) return null;
  if (now - Number(item.armed_at || 0) > PAY_TTL_SECONDS) return null;
  return item;
}

function offlineMarkup(supportUrl) {
  return {
    inline_keyboard: [[{ text: "💬 پشتیبانی رسمی", url: supportUrl || SUPPORT_FALLBACK }]],
  };
}

/**
 * What one configured button shows, computed at the edge when possible.
 * Returns null when the answer lives on the desktop (AI, orders, receipts).
 */
async function buttonView(env, config, button, userId) {
  const action = String(button.action || "");
  if (action === "menu") return menuView(config, button.target);
  if (action === "plans") return plansView(env);
  if (action === "status") return { text: await customerView(env, userId), markup: null };
  if (action === "url" && button.target) {
    return { text: `${button.label}\n${button.target}`, markup: null };
  }
  if (action === "help") {
    const payments = await paymentsRow(env);
    return {
      text: "🤝 همکاری و تبلیغ\nبرای پیوستن به تیم همکاری، با پشتیبانی در ارتباط باش.",
      markup: offlineMarkup(payments.support_url),
    };
  }
  const body = stripHtml(button.response || "");
  return body ? { text: body, markup: null } : null;
}

/** Tell the chat that an edge answer failed, without leaking internals. */
async function reportEdgeFailure(env, bot, chatId, error) {
  const detail = String(error && error.message ? error.message : error).slice(0, 120);
  try {
    await sendText(
      env,
      bot,
      chatId,
      "⛔️ این بخش در ابر خطا داد. دوباره تلاش کن؛ اگر تکرار شد به متن خطا نیاز دارم:\n" +
        detail,
    );
  } catch {
    // The report itself must not throw out of the webhook.
  }
}

function isPhoto(message) {
  if (Array.isArray(message.photo) && message.photo.length) return true;
  const document = message.document || {};
  return String(document.mime_type || "").startsWith("image/");
}

/**
 * Returns {handled} for an update answered entirely at the edge, or
 * {enqueued: jobId} for work that must reach the Windows engine.
 */
export async function handleTelegramUpdate(env, bot, update, engineOnline) {
  const config = configOf(bot);
  const now = nowSeconds();

  const post = update.channel_post;
  if (post) {
    // A source-channel post must eventually reach the local forwarder, even if
    // the PC was off when Telegram delivered it.
    const jobId = await enqueueJob(env, {
      kind: "channel_post",
      botKey: bot.bot_key,
      accountId: bot.account_id,
      payload: { account_id: bot.account_id, update },
    });
    return { enqueued: jobId };
  }

  const callback = update.callback_query;
  if (callback) {
    const data = String(callback.data || "");
    const chatId = callback.message && callback.message.chat && callback.message.chat.id;
    const userId = String((callback.from && callback.from.id) || "");
    if (chatId == null) return { handled: true };
    // The owner's panel is answered here, from D1, so it never depends on the
    // Windows computer being awake.
    // A panel that throws used to leave the owner with a dead tap and only a
    // last_error row nobody reads: say what happened in the chat instead.
    if (data.startsWith("adm:")) {
      try {
        if (await handleAdminCallback(env, bot, callback)) return { handled: true };
      } catch (error) {
        await reportEdgeFailure(env, bot, chatId, error);
        return { handled: true };
      }
    }
    // «همکاری با ما» hands out one cooperation link, straight from D1: the
    // owner is asleep and this must never wait in the engine queue.
    if (COOP_CALLBACKS.has(data)) {
      try {
        await deliverCoopLink(env, bot, chatId, callback.from || {});
      } catch (error) {
        await reportEdgeFailure(env, bot, chatId, error);
      }
      return { handled: true };
    }
    if (data === "sb:plans") {
      const view = await plansView(env);
      await sendText(env, bot, chatId, view.text, view.markup);
      return { handled: true };
    }
    if (data.startsWith("sb:buy:")) {
      const plan = await row(
        env,
        "SELECT code, name, price_toman FROM plans WHERE code=? AND active=1",
        [data.slice("sb:buy:".length)],
      );
      if (!plan) {
        await sendText(env, bot, chatId, "⛔️ این پلن در دسترس نیست.", {
          inline_keyboard: [[{ text: "📦 تعرفه‌ها", callback_data: "sb:plans" }]],
        });
        return { handled: true };
      }
      const view = await buyView(env, plan);
      if (view.configured && userId) await armPlan(env, bot.bot_key, userId, plan);
      await sendText(env, bot, chatId, view.text, view.markup);
      return { handled: true };
    }
    if (data.startsWith("sb:")) {
      const button = (config.buttons || []).find(
        (item) => item && item.id === data.slice(3),
      );
      if (button) {
        const view = await buttonView(env, config, button, userId);
        if (view && String(view.text || "").trim()) {
          await sendText(env, bot, chatId, view.text, view.markup);
          return { handled: true };
        }
        // A button with no edge answer used to send an empty message, which
        // Telegram rejects: the tap looked dead. Hand it to the desktop and
        // say what is happening when the PC is away.
        const jobId = await enqueueJob(env, {
          kind: "bot_update",
          botKey: bot.bot_key,
          accountId: bot.account_id,
          payload: { account_id: bot.account_id, update },
        });
        if (!engineOnline) {
          const payments = await paymentsRow(env);
          await sendText(env, bot, chatId, OFFLINE_NOTE, offlineMarkup(payments.support_url));
        }
        return { enqueued: jobId };
      }
    }
    // Helper flow, receipt approval callbacks and anything custom: desktop.
    const jobId = await enqueueJob(env, {
      kind: "bot_update",
      botKey: bot.bot_key,
      accountId: bot.account_id,
      payload: { account_id: bot.account_id, update },
    });
    if (!engineOnline) {
      await sendText(
        env,
        bot,
        chatId,
        "⏳ درخواست ثبت شد؛ همین که سیستم پردازش آنلاین شود، بررسی و پاسخ داده می‌شود.",
      );
    }
    return { enqueued: jobId };
  }

  const message = update.message || {};
  const chatId = message.chat && message.chat.id;
  const chatType = String((message.chat && message.chat.type) || "private");
  const userId = String((message.from && message.from.id) || "");
  if (chatId == null) return { handled: true };

  // A picture in a private chat is a payment receipt: only the desktop can
  // read the armed plan from the local database and file the receipt.
  if (isPhoto(message)) {
    if (chatType !== "private") return { handled: true };
    const armed = userId ? await armedPlan(env, bot.bot_key, userId, now) : null;
    const jobId = await enqueueJob(env, {
      kind: "bot_update",
      botKey: bot.bot_key,
      accountId: bot.account_id,
      payload: {
        account_id: bot.account_id,
        update,
        plan_code: armed ? armed.plan_code : "",
        plan_amount: armed ? armed.amount : 0,
      },
    });
    if (armed) {
      await run(env, "DELETE FROM armed_plans WHERE bot_key=? AND user_id=?", [
        bot.bot_key,
        userId,
      ]);
    }
    if (!armed) {
      await sendText(
        env,
        bot,
        chatId,
        "📦 برای ارسال رسید، اول یک پلن را از فهرست تعرفه‌ها انتخاب کن.",
        { inline_keyboard: [[{ text: "📦 تعرفه‌ها", callback_data: "sb:plans" }]] },
      );
      return { enqueued: jobId };
    }
    await sendText(
      env,
      bot,
      chatId,
      "📸 رسید دریافت شد و در صف بررسی قرار گرفت. به محض تایید، اشتراک فعال می‌شود.",
    );
    return { enqueued: jobId };
  }

  const text = String(message.text || "").trim();
  if (!text || chatType !== "private") return { handled: true };
  const command = text.startsWith("/") ? text.split(/[\s@]/)[0].toLowerCase() : "";

  // An owner answering a panel prompt (card number, plan price) must not fall
  // through to the engine queue: the prompt belongs to the cloud panel.
  if (!command && (await handleAdminText(env, bot, message))) {
    return { handled: true };
  }

  if (COOP_TEXTS.has(text) || command === "/help_us" || command === "/gift") {
    try {
      await deliverCoopLink(env, bot, chatId, message.from || {});
    } catch (error) {
      await reportEdgeFailure(env, bot, chatId, error);
    }
    return { handled: true };
  }

  // A reply-keyboard button («منوی اصلی») arrives as plain text, not as a
  // command or a callback. Without this it fell through to the desktop, so the
  // bot looked deaf while the PC was away.
  if (!command) {
    const replyButton = (config.buttons || []).find(
      (item) =>
        item &&
        String(item.keyboard || "inline") === "reply" &&
        String(item.label || "").trim() === text,
    );
    if (replyButton) {
      const view = await buttonView(env, config, replyButton, userId);
      if (view && String(view.text || "").trim()) {
        await sendText(env, bot, chatId, view.text, view.markup);
        return { handled: true };
      }
    }
  }

  if (command === "/start" && (await handleAdminStart(env, bot, chatId, userId))) {
    return { handled: true };
  }

  if (command === "/start") {
    // Only a sub-bot with a stored brand menu can be greeted here. The manager
    // bot's hub (resume, orders, exam helper) is rendered from the desktop
    // database, so its /start must reach the engine: answering it at the edge
    // sent a bare «سلام!» with no buttons at all.
    const keyboard = mainKeyboard(config);
    if (keyboard) {
      const welcome = stripHtml(config.welcome || config.title || "سلام!");
      await sendText(env, bot, chatId, welcome, keyboard);
      return { handled: true };
    }
  }
  if (command === "/plans" || command === "/tariff" || command === "/buy") {
    const view = await plansView(env);
    await sendText(env, bot, chatId, view.text, view.markup);
    return { handled: true };
  }
  if (command === "/status" || command === "/account") {
    await sendText(env, bot, chatId, await customerView(env, userId));
    return { handled: true };
  }
  if (command === "/help") {
    const view = await helpView(env, config);
    await sendText(env, bot, chatId, view.text, view.markup);
    return { handled: true };
  }

  // Free text (AI assistant / volunteer flow) and any other command: desktop.
  const jobId = await enqueueJob(env, {
    kind: "bot_update",
    botKey: bot.bot_key,
    accountId: bot.account_id,
    payload: { account_id: bot.account_id, update },
  });
  if (!engineOnline) {
    await sendText(
      env,
      bot,
      chatId,
      "⏳ پیام ثبت شد؛ همین که سیستم پردازش آنلاین شود، پاسخ داده می‌شود.",
    );
  }
  return { enqueued: jobId };
}
