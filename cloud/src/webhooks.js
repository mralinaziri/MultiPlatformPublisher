// Owner-triggered webhook switch.
//
// Registering a webhook normally runs on the Windows engine, but the engine can
// only reach the Bot API through the owner's tunnel. When that tunnel is down
// (or the PC is off) the Worker itself can register the webhooks: it already
// holds the encrypted bot tokens and Cloudflare reaches api.telegram.org.

import { all, json, nowSeconds, run } from "./db.js";
import { decryptToken } from "./crypto.js";
import { callBotApi } from "./telegram.js";

const ALLOWED_UPDATES = ["message", "callback_query", "channel_post", "my_chat_member"];
const MAX_BOTS = 20;

export async function applyWebhooks(env, request) {
  let body = {};
  try {
    body = (await request.json()) || {};
  } catch {
    body = {};
  }
  const enabled = body.enabled !== false;
  const origin = new URL(request.url).origin;
  const bots = (
    await all(
      env,
      "SELECT bot_key, account_id, enabled, token_enc, secret_token FROM bots WHERE enabled=1 ORDER BY account_id LIMIT ?",
      [MAX_BOTS],
    )
  ) || [];
  const results = [];
  for (const bot of bots) {
    const token = await decryptToken(env, bot.token_enc);
    if (!token) {
      results.push({ account_id: bot.account_id, ok: false, error: "no stored token" });
      continue;
    }
    if (enabled) {
      const url = `${origin}/tg/${bot.bot_key}/webhook`;
      const answer = await callBotApi(env, token, "setWebhook", {
        url,
        secret_token: bot.secret_token,
        allowed_updates: ALLOWED_UPDATES,
        drop_pending_updates: false,
      });
      results.push({
        account_id: bot.account_id,
        ok: Boolean(answer.ok),
        url,
        error: answer.ok ? "" : String(answer.description || "telegram error"),
      });
      await run(env, "UPDATE bots SET last_error=?, updated_at=? WHERE bot_key=?", [
        answer.ok ? null : String(answer.description || "").slice(0, 300),
        nowSeconds(),
        bot.bot_key,
      ]);
    } else {
      const answer = await callBotApi(env, token, "deleteWebhook", {
        drop_pending_updates: false,
      });
      results.push({
        account_id: bot.account_id,
        ok: Boolean(answer.ok),
        error: answer.ok ? "" : String(answer.description || "telegram error"),
      });
    }
  }
  return json({ ok: true, enabled, results });
}
