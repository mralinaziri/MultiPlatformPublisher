import { all, json, nowSeconds, row, run, unauthorized } from "./db.js";
import { timingEqual, verifyAdminRequest } from "./crypto.js";
import * as engineApi from "./engine.js";
import { handleTelegramUpdate } from "./light.js";
import { applyWebhooks, ensureWebhooks } from "./webhooks.js";

const WEBHOOK_PATH = /^\/tg\/([a-f0-9]{8,64})\/webhook$/;

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { status: 204 });

    if (url.pathname === "/health") return health(env);

    const webhook = url.pathname.match(WEBHOOK_PATH);
    if (webhook) {
      if (request.method !== "POST") return json({ ok: false, error: "POST only" }, 405);
      return intakeTelegram(request, env, ctx, webhook[1]);
    }

    if (url.pathname === "/api/infra") {
      if (!verifyAdminRequest(request, env)) return unauthorized("admin token required");
      return infra(env);
    }

    if (url.pathname === "/api/webhooks") {
      if (!verifyAdminRequest(request, env)) return unauthorized("admin token required");
      if (request.method !== "POST") return json({ ok: false, error: "POST only" }, 405);
      return applyWebhooks(env, request);
    }

    if (url.pathname.startsWith("/engine/")) {
      if (request.method !== "POST") return json({ ok: false, error: "POST only" }, 405);
      if (url.pathname === "/engine/heartbeat") return engineApi.heartbeat(request, env);
      if (url.pathname === "/engine/sync") return engineApi.sync(request, env);
      if (url.pathname === "/engine/claim") return engineApi.claim(request, env);
      if (url.pathname === "/engine/result") return engineApi.result(request, env);
    }

    return json({ ok: false, error: "not found" }, 404);
  },

  /**
   * The queue is a notification/retry channel only. The durable record is the
   * job row in D1, and the Windows engine claims jobs by polling, so a lost or
   * duplicated queue message can never duplicate an operation.
   */
  async queue(batch, env) {
    for (const message of batch.messages) {
      const jobId = message.body && message.body.job_id;
      if (!jobId) {
        message.ack();
        continue;
      }
      const job = await row(env, "SELECT state FROM jobs WHERE job_id=?", [jobId]);
      if (!job) {
        message.ack();
        continue;
      }
      if (job.state === "queued" && message.attempts > 2) {
        // Persistent backlog while the engine is away: mention it once.
        const pending = await row(
          env,
          "SELECT id FROM engine_events WHERE kind='queue_backlog' AND detail=? LIMIT 1",
          [jobId],
        );
        if (!pending) {
          await run(
            env,
            "INSERT INTO engine_events (engine_id, at, kind, detail) VALUES ('queue', ?, 'queue_backlog', ?)",
            [nowSeconds(), jobId],
          );
        }
      }
      message.ack();
    }
  },

  async scheduled(_event, env, ctx) {
    ctx.waitUntil(maintenance(env));
    // Self-healing webhooks: the bots keep answering from the edge even when
    // the Windows engine died before it could register them.
    ctx.waitUntil(
      ensureWebhooks(env).catch(async (error) => {
        try {
          await run(
            env,
            "INSERT INTO incidents (at, kind, detail) VALUES (?, 'webhook_check_error', ?)",
            [nowSeconds(), String(error).slice(0, 300)],
          );
        } catch {
          // A failing webhook check must never fail the whole cron.
        }
      }),
    );
  },
};

export { EnginePresence } from "./presence.js";

async function health(env) {
  let d1 = "ok";
  try {
    await all(env, "SELECT 1 AS ok");
  } catch {
    d1 = "error";
  }
  let engine = { state: "offline", engine: null, age: null };
  try {
    engine = await engineApi.engineState(env);
  } catch {
    engine = { state: "unknown", engine: null, age: null };
  }
  return json({
    ok: d1 === "ok",
    d1,
    engine_state: engine.state,
    engine_age_seconds: engine.age,
    server_time: nowSeconds(),
  });
}

async function intakeTelegram(request, env, ctx, botKey) {
  // Telegram must always receive 200 within a few seconds, otherwise it
  // retries the same update and eventually disables the webhook.
  let bot = null;
  try {
    bot = await row(env, "SELECT * FROM bots WHERE bot_key=?", [botKey]);
  } catch {
    return new Response("ok");
  }
  if (!bot || !bot.enabled) return new Response("ok");
  const secret = request.headers.get("x-telegram-bot-api-secret-token") || "";
  if (!bot.secret_token || !timingEqual(secret, bot.secret_token)) {
    return new Response("forbidden", { status: 403 });
  }
  let update = null;
  try {
    update = await request.json();
  } catch {
    update = null;
  }
  if (!update) return new Response("ok");
  ctx.waitUntil(processUpdate(env, bot, update));
  return new Response("ok");
}

async function processUpdate(env, bot, update) {
  const now = nowSeconds();
  try {
    const engine = await engineApi.engineState(env);
    const online = engine.state === "online";
    const outcome = await handleTelegramUpdate(env, bot, update, online);
    await run(
      env,
      "UPDATE bots SET last_update_id=?, last_update_at=?, last_error=NULL, updated_at=? WHERE bot_key=?",
      [Number(update.update_id || 0), now, now, bot.bot_key],
    );
    await run(
      env,
      "INSERT INTO bot_events (bot_key, at, kind, detail) VALUES (?, ?, ?, ?)",
      [
        bot.bot_key,
        now,
        outcome.enqueued ? "enqueued" : "answered",
        outcome.enqueued ? String(outcome.enqueued) : String(update.update_id || ""),
      ],
    );
  } catch (error) {
    try {
      await run(
        env,
        "UPDATE bots SET last_error=?, updated_at=? WHERE bot_key=?",
        [String(error).slice(0, 300), now, bot.bot_key],
      );
    } catch {
      // Never let bookkeeping turn a delivered update into a Telegram retry.
    }
  }
}

async function infra(env) {
  const now = nowSeconds();
  const engine = await engineApi.engineState(env);
  const counts = await row(
    env,
    `SELECT
       SUM(CASE WHEN state='queued' THEN 1 ELSE 0 END) AS queued,
       SUM(CASE WHEN state='leased' THEN 1 ELSE 0 END) AS leased,
       SUM(CASE WHEN state='done' THEN 1 ELSE 0 END) AS done,
       SUM(CASE WHEN state='failed' THEN 1 ELSE 0 END) AS failed,
       SUM(CASE WHEN state='unknown_result' THEN 1 ELSE 0 END) AS unknown_result
     FROM jobs`,
  );
  const bots = await all(
    env,
    `SELECT bot_key, account_id, username, enabled, last_update_id, last_update_at, last_error
       FROM bots ORDER BY account_id ASC`,
  );
  const recentJobs = await all(
    env,
    `SELECT job_id, kind, state, attempts, created_at, updated_at, error
       FROM jobs ORDER BY created_at DESC LIMIT 15`,
  );
  const incidents = await all(
    env,
    "SELECT at, kind, detail FROM incidents ORDER BY id DESC LIMIT 20",
  );
  const events = await all(
    env,
    "SELECT bot_key, at, kind, detail FROM bot_events ORDER BY id DESC LIMIT 15",
  );
  const lastSuccess = await row(
    env,
    "SELECT job_id, kind, updated_at FROM jobs WHERE state='done' ORDER BY updated_at DESC LIMIT 1",
  );
  const lastHeartbeat = engine.engine ? Number(engine.engine.last_seen || 0) : 0;
  const webhookOrigin = String(env.PUBLIC_ORIGIN || "").replace(/\/$/, "");
  for (const bot of bots) {
    bot.webhook_expected = webhookOrigin
      ? `${webhookOrigin}/tg/${bot.bot_key}/webhook`
      : "";
  }
  return json({
    ok: true,
    server_time: now,
    cloud: { worker: "online", d1: "connected" },
    engine: {
      state: engine.state,
      id: engine.engine ? engine.engine.engine_id : "",
      version: engine.engine ? engine.engine.version : "",
      last_heartbeat: lastHeartbeat,
      age_seconds: engine.age,
      running_jobs: engine.engine ? engine.engine.running_jobs : 0,
      pending_jobs: engine.engine ? engine.engine.pending_jobs : 0,
      internet: engine.engine ? engine.engine.internet : "",
      telegram: engine.engine ? engine.engine.telegram : "",
    },
    queue: {
      healthy: Number((counts && counts.failed) || 0) === 0,
      backlog: Number((counts && counts.queued) || 0),
      ...counts,
    },
    bots,
    last_success: lastSuccess,
    incidents,
    events,
    recent_jobs: recentJobs,
  });
}

async function maintenance(env) {
  const now = nowSeconds();
  const stale = Number(env.ENGINE_STALE_SECONDS || 300);
  try {
    const goingOffline = await all(
      env,
      "SELECT engine_id FROM engines WHERE status!='offline' AND last_seen < ?",
      [now - stale],
    );
    for (const item of goingOffline) {
      await run(env, "UPDATE engines SET status='offline', updated_at=? WHERE engine_id=?", [
        now,
        item.engine_id,
      ]);
      await run(
        env,
        "INSERT INTO incidents (at, kind, detail) VALUES (?, 'engine_offline', ?)",
        [now, `heartbeat older than ${stale}s (${item.engine_id})`],
      );
    }

    const expired = await all(
      env,
      "SELECT job_id, attempts, max_attempts FROM jobs WHERE state='leased' AND lease_until < ?",
      [now],
    );
    for (const job of expired) {
      const over = Number(job.attempts || 0) >= Number(job.max_attempts || 5);
      await run(
        env,
        "UPDATE jobs SET state=?, error=?, lease_until=0, updated_at=? WHERE job_id=? AND state='leased'",
        [
          over ? "failed" : "queued",
          over ? "LEASE_EXPIRED_MAX_ATTEMPTS" : "LEASE_EXPIRED",
          now,
          job.job_id,
        ],
      );
    }

    await run(env, "DELETE FROM bot_events WHERE at < ?", [now - 30 * 86400]);
    await run(env, "DELETE FROM engine_events WHERE at < ?", [now - 30 * 86400]);
    // Finished jobs are receipts, not state: a week is plenty to look one up.
    // Queued, leased and failed rows stay so nothing still owed is lost.
    await run(env, "DELETE FROM jobs WHERE state='done' AND updated_at < ?", [
      now - 7 * 86400,
    ]);
  } catch (error) {
    try {
      await run(env, "INSERT INTO incidents (at, kind, detail) VALUES (?, 'cron_error', ?)", [
        now,
        String(error).slice(0, 300),
      ]);
    } catch {
      // A failing cron must stay quiet rather than throw every five minutes.
    }
  }
}
