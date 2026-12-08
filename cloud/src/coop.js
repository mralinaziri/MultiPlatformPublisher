// «همکاری با ما»: one cooperation link per volunteer, handed out from D1.
//
// The owner cannot add the bots to 144 groups by hand, so a volunteer who taps
// the button gets one link of their own: they join, add the bot, done. The link
// is claimed once and never shown to a second person, and the whole path is
// answered by the Worker — the Windows computer is never involved.

import { all, nowSeconds, row, run } from "./db.js";
import { sendText } from "./telegram.js";

const PAGE = 6;
const GUIDE = "روی دکمهٔ کپی بزن، در تلگرام باز کن، عضو شو و ربات ما را ادمین کن.";

/** Any of these taps means «راه من را برای همکاری بده». */
export const COOP_CALLBACKS = new Set([
  "h:help",
  "h:join",
  "h:more",
  "co:start",
  "co:menu",
  "co:start:welcome",
  "co:next",
  "co:tasks",
]);

export const COOP_TEXTS = new Set(["🤝 همکاری با ما", "همکاری با ما", "/help_us", "/gift"]);

/**
 * Accepts what an owner pastes and returns a t.me URL or null.
 * Group invites (t.me/+hash) and bot add links (t.me/<bot>?startgroup=…) both
 * pass through unchanged apart from the scheme.
 */
export function normalizeLink(raw) {
  let value = String(raw || "").trim();
  if (!value) return null;
  value = value.replace(/\s+/g, "");
  value = value.replace(/^https?:\/\//i, "");
  value = value.replace(/^(www\.)?t\.me\//i, "");
  value = value.replace(/^telegram\.me\//i, "");
  if (!value) return null;
  // A pasted fragment like "?startgroup=1" has no invite or bot name: sending
  // it would hand the volunteer a t.me link that opens nothing.
  if (value.startsWith("?") || value.startsWith("/") || value.startsWith(".")) return null;
  if (value.startsWith("+") || value.startsWith("joinchat/")) {
    return `https://t.me/${value}`;
  }
  if (!/^[A-Za-z0-9_?=&%./+-]{3,120}$/.test(value)) return null;
  if (!/[A-Za-z0-9]{2,}/.test(value)) return null;
  return `https://t.me/${value}`;
}

function displayName(from) {
  const first = String((from && from.first_name) || "").trim();
  const last = String((from && from.last_name) || "").trim();
  const username = String((from && from.username) || "").trim();
  const full = [first, last].filter(Boolean).join(" ");
  if (username) return `${full || username} (@${username})`;
  return full || "همکار";
}

function adminIdsOf(bot) {
  try {
    const config = JSON.parse((bot && bot.config_json) || "{}");
    return Array.isArray(config.admin_ids) ? config.admin_ids.map(String) : [];
  } catch {
    return [];
  }
}

async function notifyAdmins(env, bot, text) {
  for (const adminId of adminIdsOf(bot)) {
    if (!/^\d+$/.test(adminId)) continue;
    await sendText(env, bot, adminId, text);
  }
}

const EMPTY_NOTICE_KIND = "coop_empty";
const EMPTY_NOTICE_SECONDS = 3600;

/**
 * «لینک آزاد نیست» at most once an hour per bot.
 *
 * Every volunteer who taps while the pool is empty used to send the owner
 * another identical warning; the marker lives in bot_events so it survives a
 * new isolate, and a second warning inside the hour is dropped.
 */
async function notifyAdminsOnce(env, bot, text) {
  const now = nowSeconds();
  const key = String((bot && bot.bot_key) || "");
  const seen = await row(
    env,
    "SELECT id FROM bot_events WHERE bot_key=? AND kind=? AND at>=? LIMIT 1",
    [key, EMPTY_NOTICE_KIND, now - EMPTY_NOTICE_SECONDS],
  );
  if (seen) return false;
  await run(
    env,
    "INSERT INTO bot_events (bot_key, at, kind, detail) VALUES (?, ?, ?, '')",
    [key, now, EMPTY_NOTICE_KIND],
  );
  await notifyAdmins(env, bot, text);
  return true;
}

async function markDelivered(env, link, from) {
  const now = nowSeconds();
  await run(
    env,
    "UPDATE coop_links SET deliveries=deliveries+1, updated_at=? WHERE id=?",
    [now, link.id],
  );
  try {
    await run(
      env,
      "INSERT INTO coop_deliveries (link_id, user_id, at) VALUES (?, ?, ?)",
      [Number(link.id), String((from && from.id) || ""), now],
    );
  } catch {
    // The history row is bookkeeping: a volunteer must never lose their link
    // because that insert failed.
  }
}

/** The volunteer's own link, or a freshly claimed one, or nothing left. */
export async function claimLink(env, from) {
  const userId = String((from && from.id) || "");
  if (!userId) return { status: "empty", link: null };
  const mine = await row(
    env,
    "SELECT id, url, note FROM coop_links WHERE assigned_user_id=? ORDER BY id LIMIT 1",
    [userId],
  );
  if (mine) {
    await markDelivered(env, mine, from);
    return { status: "same", link: mine };
  }
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const free = await row(
      env,
      `SELECT id, url, note FROM coop_links
        WHERE active=1 AND assigned_user_id='' ORDER BY position ASC, id ASC LIMIT 1`,
    );
    if (!free) return { status: "empty", link: null };
    const now = nowSeconds();
    let changes = 0;
    try {
      const result = await run(
        env,
        `UPDATE coop_links SET assigned_user_id=?, assigned_name=?, assigned_at=?, updated_at=?
          WHERE id=? AND assigned_user_id=''`,
        [userId, displayName(from), now, now, Number(free.id)],
      );
      changes = Number((result && result.meta && result.meta.changes) || 0);
    } catch (error) {
      // Two taps at the same instant can race the one-link-per-user index. The
      // winner already stored a link for this user, so show that one.
      const raced = await row(
        env,
        "SELECT id, url, note FROM coop_links WHERE assigned_user_id=? ORDER BY id LIMIT 1",
        [userId],
      );
      if (raced) {
        await markDelivered(env, raced, from);
        return { status: "same", link: raced };
      }
      continue;
    }
    if (changes === 1) {
      await markDelivered(env, free, from);
      return { status: "assigned", link: free };
    }
  }
  return { status: "empty", link: null };
}

function linkMarkup(url) {
  return {
    inline_keyboard: [
      [{ text: "📋 کپی لینک", copy_text: { text: url } }],
      [{ text: "↗️ باز کردن لینک", url }],
    ],
  };
}

function plainMarkup(url) {
  return {
    inline_keyboard: [[{ text: "↗️ باز کردن لینک", url }]],
  };
}

/**
 * Answers the cooperation button. Returns the outcome so tests can assert on
 * it; the message itself never mentions a promo code or a task batch.
 */
export async function deliverCoopLink(env, bot, chatId, from) {
  const claimed = await claimLink(env, from);
  if (!claimed.link) {
    await sendText(
      env,
      bot,
      chatId,
      "🤝 همکاری با ما\n\nفعلاً لینک آزاد نیست؛ همین که لینک تازه اضافه شود، از همین دکمه می‌گیری.",
    );
    await notifyAdminsOnce(
      env,
      bot,
      "⚠️ لینک همکاری آزاد تمام شد و یک نفر درخواست داد. لینک تازه از «پنل مدیریت → 🔗 لینک‌های همکاری» اضافه کن.",
    );
    return { status: "empty" };
  }
  const text = `🤝 همکاری با ما\n\n${claimed.link.url}\n\n${GUIDE}`;
  const first = await sendText(env, bot, chatId, text, linkMarkup(claimed.link.url));
  if (first && first.ok === false) {
    // A client that rejects `copy_text` still gets the link itself.
    await sendText(env, bot, chatId, text, plainMarkup(claimed.link.url));
  }
  return { status: claimed.status, link: claimed.link };
}

// ---------------------------------------------------------------- owner views

export async function coopStats(env) {
  const value = await row(
    env,
    `SELECT
       SUM(CASE WHEN active=1 AND assigned_user_id='' THEN 1 ELSE 0 END) AS free,
       SUM(CASE WHEN assigned_user_id<>'' THEN 1 ELSE 0 END) AS assigned,
       COUNT(*) AS total
     FROM coop_links`,
  );
  return {
    free: Number((value && value.free) || 0),
    assigned: Number((value && value.assigned) || 0),
    total: Number((value && value.total) || 0),
  };
}

function when(seconds) {
  const value = Number(seconds || 0);
  if (!value) return "—";
  const age = nowSeconds() - value;
  if (age < 3600) return `${Math.max(1, Math.round(age / 60))} دقیقه پیش`;
  if (age < 172800) return `${Math.round(age / 3600)} ساعت پیش`;
  return `${Math.round(age / 86400)} روز پیش`;
}

export async function coopHomeView(env) {
  const stat = await coopStats(env);
  const rows = await all(
    env,
    `SELECT id, url, active, assigned_user_id, assigned_name, assigned_at, deliveries, position
       FROM coop_links ORDER BY position ASC, id ASC LIMIT ?`,
    [PAGE],
  );
  const lines = [
    "🔗 لینک‌های همکاری",
    "",
    `مانده: ${stat.free} لینک آزاد از ${stat.total} — تحویل‌شده: ${stat.assigned}`,
    "",
  ];
  const keyboard = [];
  if (!rows.length) {
    lines.push("هنوز لینکی اضافه نشده. با «➕ افزودن لینک» یک لینک دعوت گروه یا لینک افزودن ربات بفرست.");
  }
  for (const link of rows) {
    const state = link.assigned_user_id
      ? `👤 ${String(link.assigned_name || link.assigned_user_id).slice(0, 18)} · ${when(link.assigned_at)}`
      : "🟢 آزاد";
    lines.push(
      `${link.active ? "" : "⛔️ "}${link.url.replace("https://t.me/", "")} — ${state}`,
    );
    keyboard.push([
      {
        text: `${link.active ? "🟢" : "⛔️"} ${link.url.replace("https://t.me/", "").slice(0, 26)}`,
        callback_data: `adm:cl1:${link.id}`,
      },
    ]);
  }
  keyboard.push([{ text: "➕ افزودن لینک", callback_data: "adm:cla" }]);
  keyboard.push([{ text: "🔙 پنل", callback_data: "adm:home" }]);
  return { text: lines.join("\n").slice(0, 3500), markup: { inline_keyboard: keyboard } };
}

export async function coopLinkView(env, linkId) {
  const link = await row(
    env,
    `SELECT id, url, note, active, assigned_user_id, assigned_name, assigned_at, deliveries, position
       FROM coop_links WHERE id=?`,
    [Number(linkId) || 0],
  );
  if (!link) {
    return {
      text: "⛔️ این لینک پیدا نشد.",
      markup: { inline_keyboard: [[{ text: "🔗 لینک‌ها", callback_data: "adm:cl" }]] },
    };
  }
  const lines = [
    `🔗 لینک #${link.id}`,
    "",
    link.url,
    `وضعیت: ${link.active ? "فعال" : "غیرفعال"}`,
    link.assigned_user_id
      ? `تحویل به: ${link.assigned_name || "—"} (${link.assigned_user_id}) — ${when(link.assigned_at)}`
      : "تحویل به: هنوز به کسی داده نشده",
    `تعداد دست‌دادن: ${link.deliveries}`,
  ];
  const keyboard = [
    [{ text: link.active ? "⛔️ غیرفعال" : "✅ فعال", callback_data: `adm:clt:${link.id}` }],
    [
      { text: "✏️ ویرایش لینک", callback_data: `adm:cle:${link.id}` },
      { text: "🗑 حذف", callback_data: `adm:cld:${link.id}` },
    ],
    [
      { text: "▲ بالا", callback_data: `adm:clm:${link.id}:up` },
      { text: "▼ پایین", callback_data: `adm:clm:${link.id}:down` },
    ],
    [{ text: "🔙 لینک‌ها", callback_data: "adm:cl" }],
  ];
  return { text: lines.join("\n"), markup: { inline_keyboard: keyboard } };
}

export async function addCoopLink(env, raw) {
  const url = normalizeLink(raw);
  if (!url) return { ok: false, reason: "لینک معتبر نیست؛ نمونه: https://t.me/+AbCdEf یا t.me/mybot?startgroup=1" };
  const last = await row(env, "SELECT COALESCE(MAX(position), 0) AS p FROM coop_links");
  const now = nowSeconds();
  const result = await run(
    env,
    `INSERT INTO coop_links (url, position, active, created_at, updated_at)
     VALUES (?, ?, 1, ?, ?)`,
    [url, Number((last && last.p) || 0) + 1, now, now],
  );
  return { ok: true, url, id: Number((result && result.meta && result.meta.last_row_id) || 0) };
}

export async function editCoopLink(env, linkId, raw) {
  const url = normalizeLink(raw);
  if (!url) return { ok: false, reason: "لینک معتبر نیست." };
  await run(env, "UPDATE coop_links SET url=?, updated_at=? WHERE id=?", [
    url,
    nowSeconds(),
    Number(linkId) || 0,
  ]);
  return { ok: true, url };
}

export async function toggleCoopLink(env, linkId) {
  const link = await row(env, "SELECT id, active FROM coop_links WHERE id=?", [Number(linkId) || 0]);
  if (!link) return null;
  const next = Number(link.active) ? 0 : 1;
  await run(env, "UPDATE coop_links SET active=?, updated_at=? WHERE id=?", [
    next,
    nowSeconds(),
    link.id,
  ]);
  return next;
}

export async function deleteCoopLink(env, linkId) {
  await run(env, "DELETE FROM coop_links WHERE id=?", [Number(linkId) || 0]);
}

/** Swap the position of this link with its neighbour in that direction. */
export async function moveCoopLink(env, linkId, direction) {
  const id = Number(linkId) || 0;
  const current = await row(env, "SELECT id, position FROM coop_links WHERE id=?", [id]);
  if (!current) return false;
  const neighbour = await row(
    env,
    direction === "up"
      ? "SELECT id, position FROM coop_links WHERE position < ? ORDER BY position DESC, id DESC LIMIT 1"
      : "SELECT id, position FROM coop_links WHERE position > ? ORDER BY position ASC, id ASC LIMIT 1",
    [Number(current.position)],
  );
  if (!neighbour) return false;
  await run(env, "UPDATE coop_links SET position=? WHERE id=?", [
    Number(neighbour.position),
    current.id,
  ]);
  await run(env, "UPDATE coop_links SET position=? WHERE id=?", [
    Number(current.position),
    neighbour.id,
  ]);
  return true;
}
