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

// `getWebhookInfo` is one Bot API call per bot, so a repair pass stays cheap.
export function expectedWebhookUrl(origin, botKey) {
  return `${String(origin || "").replace(/\/$/, "")}/tg/${botKey}/webhook`;
}

/**
 * Keep every enabled bot on the cloud webhook, even if the Windows engine went
 * away before it could register one. Without this a bot whose webhook never
 * got set falls back to local long polling and goes silent whenever the PC is
 * off — the exact failure the always-on layer exists to prevent.
 *
 * A cron invocation has no request URL, so the public origin comes from the
 * PUBLIC_ORIGIN var (the deployment's own workers.dev URL).
 */
export async function ensureWebhooks(env) {
  const origin = String(env.PUBLIC_ORIGIN || "").replace(/\/$/, "");
  if (!origin) return { ok: false, error: "PUBLIC_ORIGIN is not configured" };
  const bots = await all(
    env,
    "SELECT bot_key, account_id, token_enc, secret_token FROM bots WHERE enabled=1 ORDER BY account_id LIMIT ?",
    [MAX_BOTS],
  );
  const repaired = [];
  for (const bot of bots) {
    const token = await decryptToken(env, bot.token_enc);
    if (!token) continue;
    const expected = expectedWebhookUrl(origin, bot.bot_key);
    let info = { ok: false };
    try {
      info = await callBotApi(env, token, "getWebhookInfo", {});
    } catch {
      info = { ok: false };
    }
    const current = info.ok ? String((info.result && info.result.url) || "") : "";
    if (info.ok && current === expected) continue;
    // A failed probe is retried on the next cron; only a wrong/missing url is
    // repaired here.
    const answer = await callBotApi(env, token, "setWebhook", {
      url: expected,
      secret_token: bot.secret_token,
      allowed_updates: ALLOWED_UPDATES,
      drop_pending_updates: false,
    });
    const ok = Boolean(answer.ok);
    repaired.push({
      account_id: bot.account_id,
      ok,
      previous: current,
      error: ok ? "" : String(answer.description || "telegram error").slice(0, 200),
    });
    if (ok) {
      await run(
        env,
        "INSERT INTO incidents (at, kind, detail) VALUES (?, 'webhook_repaired', ?)",
        [nowSeconds(), `bot #${bot.account_id} was not on the cloud webhook`],
      );
    }
  }
  return { ok: true, checked: bots.length, repaired };
}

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
