// Minimal Telegram Bot API client for the light (edge) answers.
// Only text + inline keyboards are sent from the Worker; media, receipts and
// MTProto work belong to the Windows engine.

import { decryptToken } from "./crypto.js";
import { nowSeconds, run } from "./db.js";

const DEFAULT_API = "https://api.telegram.org";

export async function callBotApi(env, token, method, payload, apiBase = DEFAULT_API) {
  if (!token) return { ok: false, description: "missing bot token" };
  let response;
  try {
    response = await fetch(`${apiBase}/bot${token}/${method}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  } catch (error) {
    return { ok: false, description: String(error) };
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok || !data || data.ok !== true) {
    return {
      ok: false,
      status: response.status,
      description: (data && data.description) || "telegram error",
    };
  }
  return { ok: true, result: data.result };
}

export async function botToken(env, bot) {
  try {
    return await decryptToken(env, bot.token_enc);
  } catch {
    return "";
  }
}

export async function sendText(env, bot, chatId, text, markup) {
  const token = await botToken(env, bot);
  const payload = {
    chat_id: chatId,
    text: String(text || "").slice(0, 4096),
    disable_web_page_preview: true,
  };
  if (markup) payload.reply_markup = markup;
  const answer = await callBotApi(
    env,
    token,
    "sendMessage",
    payload,
    env.TELEGRAM_API_BASE || DEFAULT_API,
  );
  if (!answer.ok) {
    // A rejected send is otherwise invisible: the update was delivered, the
    // webhook answered 200 and nothing retries. Record it on the bot row.
    try {
      await run(env, "UPDATE bots SET last_error=?, updated_at=? WHERE bot_key=?", [
        `sendMessage: ${String(answer.description || "failed")}`.slice(0, 300),
        nowSeconds(),
        bot.bot_key,
      ]);
    } catch {
      // bookkeeping must never break the reply path
    }
  }
  return answer;
}
