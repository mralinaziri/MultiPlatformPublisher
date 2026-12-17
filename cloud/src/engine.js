// Windows engine API. Every request is HMAC signed by the local engine, and
// every job carries a unique job_id used as the idempotency key on both sides.

import { all, badRequest, first, json, nowSeconds, row, run } from "./db.js";
import {
  clearPending,
  paymentsMatchCloud,
  plansMatchCloud,
  recordEngineHash,
  syncGate,
} from "./sync.js";
import { encryptToken, randomToken, verifyEngineRequest } from "./crypto.js";

const JOB_STATES = new Set(["done", "failed", "unknown_result"]);

export async function engineState(env, now = nowSeconds()) {
  const stale = Number(env.ENGINE_STALE_SECONDS || 300);
  const engine = await row(
    env,
    "SELECT engine_id, version, status, last_seen, running_jobs, pending_jobs, internet, telegram FROM engines ORDER BY last_seen DESC LIMIT 1",
  );
  if (!engine || !engine.last_seen) return { state: "offline", engine: null, age: null };
  const age = now - Number(engine.last_seen);
  const state = age <= 60 ? "online" : age <= stale ? "stale" : "offline";
  return { state, engine, age };
}

export function webhookUrl(request, botKey) {
  return `${new URL(request.url).origin}/tg/${botKey}/webhook`;
}

export async function enqueueJob(env, options) {
  const now = nowSeconds();
  const jobId = crypto.randomUUID();
  const maxAttempts = Number(options.maxAttempts || 5);
  await run(
    env,
    `INSERT INTO jobs (job_id, kind, bot_key, account_id, payload, state, attempts,
        max_attempts, not_before, lease_until, created_at, updated_at)
     VALUES (?, ?, ?, ?, ?, 'queued', 0, ?, ?, 0, ?, ?)`,
    [
      jobId,
      String(options.kind || ""),
      String(options.botKey || ""),
      options.accountId == null ? null : Number(options.accountId),
      JSON.stringify(options.payload || {}),
      maxAttempts,
      Number(options.notBefore || now),
      now,
      now,
    ],
  );
  try {
    await env.QUEUE_JOBS.send({ job_id: jobId });
  } catch {
    // The queue is a notification/retry channel only; the job is already
    // durable in D1 and the engine claims by polling, so a send failure must
    // never lose the job.
  }
  return jobId;
}

async function readJson(request) {
  const text = await request.text();
  let body = {};
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = null;
  }
  return { text, body };
}

async function verified(request, env) {
  const { text, body } = await readJson(request);
  if (body === null) return { error: badRequest("invalid json") };
  const check = await verifyEngineRequest(request, env, text);
  if (!check.ok) return { error: json({ ok: false, error: check.error }, 401) };
  return { body, engineId: check.engineId };
}

// ---------------------------------------------------------------- heartbeat

export async function heartbeat(request, env) {
  const auth = await verified(request, env);
  if (auth.error) return auth.error;
  const body = auth.body;
  const engineId = auth.engineId;
  const now = nowSeconds();
  const status = String(body.status || "online").slice(0, 24);
  await run(
    env,
    `INSERT INTO engines (engine_id, version, status, last_seen, running_jobs, pending_jobs,
        internet, telegram, cpu_percent, memory_percent, uptime_seconds, updated_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
     ON CONFLICT(engine_id) DO UPDATE SET
        version=excluded.version, status=excluded.status, last_seen=excluded.last_seen,
        running_jobs=excluded.running_jobs, pending_jobs=excluded.pending_jobs,
        internet=excluded.internet, telegram=excluded.telegram,
        cpu_percent=excluded.cpu_percent, memory_percent=excluded.memory_percent,
        uptime_seconds=excluded.uptime_seconds, updated_at=excluded.updated_at`,
    [
      engineId,
      String(body.version || "").slice(0, 32),
      status,
      now,
      Number(body.running_jobs || 0),
      Number(body.pending_jobs || 0),
      String(body.internet || "").slice(0, 24),
      String(body.telegram || "").slice(0, 24),
      Number(body.cpu_percent || 0),
      Number(body.memory_percent || 0),
      Number(body.uptime_seconds || 0),
      now,
    ],
  );
  // A dead local tunnel is invisible from here unless the engine says so.
  // One row per hour is enough: /status lists the newest bot_events, so the
  // owner sees why sends stopped even when the engine could not chat.
  if (body.tunnel_down) {
    const seen = await first(
      env,
      "SELECT COUNT(*) AS n FROM bot_events WHERE kind='tunnel_down' AND at>=?",
      [now - 3600],
      "n",
    );
    if (!seen) {
      await run(
        env,
        "INSERT INTO bot_events (bot_key, at, kind, detail) VALUES (?, ?, 'tunnel_down', ?)",
        [engineId, now, String(Number(body.tunnel_port || 0) || "")],
      );
    }
  }
  const pending = await first(
    env,
    "SELECT COUNT(*) AS n FROM jobs WHERE state IN ('queued','leased')",
    [],
    "n",
  );
  return json({
    ok: true,
    engine_state: "online",
    pending_jobs: pending || 0,
    server_time: now,
  });
}

// --------------------------------------------------------------------- sync

export async function sync(request, env) {
  const auth = await verified(request, env);
  if (auth.error) return auth.error;
  const body = auth.body;
  const now = nowSeconds();
  const existing = await all(env, "SELECT bot_key, account_id, secret_token FROM bots");
  const byAccount = new Map(existing.map((item) => [Number(item.account_id), item]));
  const seen = new Set();
  const answer = [];

  for (const bot of Array.isArray(body.bots) ? body.bots : []) {
    const accountId = Number(bot.account_id || 0);
    if (!accountId) continue;
    seen.add(accountId);
    const current = byAccount.get(accountId);
    const botKey = current ? current.bot_key : randomToken(16);
    const secret = current && current.secret_token ? current.secret_token : randomToken(24);
    const encrypted = bot.token ? await encryptToken(env, String(bot.token)) : current ? null : "";
    if (encrypted === null) {
      // Keep the stored ciphertext when the engine did not resend the token.
      await run(
        env,
        `INSERT INTO bots (bot_key, account_id, username, secret_token, config_json, enabled, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(account_id) DO UPDATE SET
           username=excluded.username, config_json=excluded.config_json,
           enabled=excluded.enabled, updated_at=excluded.updated_at`,
        [
          botKey,
          accountId,
          String(bot.username || "").slice(0, 64),
          secret,
          JSON.stringify(bot.config || {}),
          bot.enabled === false ? 0 : 1,
          now,
          now,
        ],
      );
    } else {
      await run(
        env,
        `INSERT INTO bots (bot_key, account_id, username, token_enc, secret_token, config_json, enabled, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(account_id) DO UPDATE SET
           username=excluded.username, token_enc=excluded.token_enc,
           config_json=excluded.config_json, enabled=excluded.enabled, updated_at=excluded.updated_at`,
        [
          botKey,
          accountId,
          String(bot.username || "").slice(0, 64),
          encrypted,
          secret,
          JSON.stringify(bot.config || {}),
          bot.enabled === false ? 0 : 1,
          now,
          now,
        ],
      );
    }
    answer.push({
      account_id: accountId,
      bot_key: botKey,
      webhook_url: webhookUrl(request, botKey),
      secret_token: secret,
      enabled: bot.enabled !== false,
    });
  }

  // A bot removed locally is disabled here too, never deleted: its historic
  // events remain readable in the panel.
  for (const item of existing) {
    if (!seen.has(Number(item.account_id))) {
      await run(env, "UPDATE bots SET enabled=0, updated_at=? WHERE account_id=?", [
        now,
        Number(item.account_id),
      ]);
    }
  }

  const plans = (Array.isArray(body.plans) ? body.plans : []).filter((plan) =>
    String(plan.code || ""),
  );
  const settings = {};
  const plansGate = await syncGate(env, "plans", String(body.plans_hash || ""), now);
  if (plansGate.pending && (await plansMatchCloud(env, plans))) {
    // The engine already applied the panel edit; this is the confirmation.
    await clearPending(env, "plans", now);
    plansGate.pending = false;
    plansGate.accept = true;
  }
  settings.plans = { pending: plansGate.pending, revision: plansGate.revision };
  // A pending panel edit keeps the cloud value until the engine reports the
  // same content back (K-074). D1 allows at most 100 bound parameters per
  // query: 7 columns per plan means at most 14 plans in one statement (the
  // catalog has 16 rows since migration v35).
  for (const chunk of plansGate.accept ? chunks(plans, D1_PLAN_CHUNK) : []) {
    const values = chunk.map(() => "(?, ?, ?, ?, ?, ?, ?)").join(",");
    const params = [];
    for (const plan of chunk) {
      params.push(
        String(plan.code || ""),
        String(plan.name || "").slice(0, 120),
        Number(plan.price_toman || 0),
        Number(plan.group_limit || 0),
        Number(plan.duration_days || 0),
        plan.active === false ? 0 : 1,
        Number(plan.sort || 0),
      );
    }
    await run(
      env,
      `INSERT INTO plans (code, name, price_toman, group_limit, duration_days, active, sort)
       VALUES ${values}
       ON CONFLICT(code) DO UPDATE SET
         name=excluded.name, price_toman=excluded.price_toman,
         group_limit=excluded.group_limit, duration_days=excluded.duration_days,
         active=excluded.active, sort=excluded.sort`,
      params,
    );
  }

  const payments = body.payments || {};
  const paymentsGate = await syncGate(
    env,
    "payments",
    String(body.payments_hash || ""),
    now,
  );
  if (paymentsGate.pending && (await paymentsMatchCloud(env, payments))) {
    await clearPending(env, "payments", now);
    paymentsGate.pending = false;
    paymentsGate.accept = true;
  }
  settings.payments = { pending: paymentsGate.pending, revision: paymentsGate.revision };
  if (paymentsGate.accept && Object.keys(payments).length) {
    await run(
      env,
      `INSERT INTO payments (id, card_number, card_owner, instructions, support_url, configured, updated_at)
       VALUES (1, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET
         card_number=excluded.card_number, card_owner=excluded.card_owner,
         instructions=excluded.instructions, support_url=excluded.support_url,
         configured=excluded.configured, updated_at=excluded.updated_at`,
      [
        String(payments.card_number || ""),
        String(payments.card_owner || ""),
        String(payments.instructions || "").slice(0, 500),
        String(payments.support_url || "").slice(0, 300),
        payments.configured ? 1 : 0,
        now,
      ],
    );
  }

  // The engine sends the customer mirror only when it actually changed (a
  // digest), because re-writing every row every five minutes would exhaust the
  // D1 free plan's 100,000 rows-written-per-day budget.
  if (body.customers_included !== false) {
    const customers = (Array.isArray(body.customers) ? body.customers : []).filter(
      (customer) => String(customer.telegram_user_id || "").trim(),
    );
    // 10 columns per customer, so 10 customers keep the statement at 100.
    for (const chunk of chunks(customers, D1_CUSTOMER_CHUNK)) {
      const values = chunk.map(() => "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)").join(",");
      const params = [];
      for (const customer of chunk) {
        params.push(
          String(customer.telegram_user_id || "").trim(),
          String(customer.code || "").slice(0, 32),
          String(customer.display_name || "").slice(0, 120),
          String(customer.status || "").slice(0, 32),
          Number(customer.balance || 0),
          String(customer.plan_code || "").slice(0, 40),
          Number(customer.group_limit || 0),
          Number(customer.daily_limit || 0),
          Number(customer.daily_used || 0),
          now,
        );
      }
      await run(
        env,
        `INSERT INTO customers (telegram_user_id, code, display_name, status, balance, plan_code,
            group_limit, daily_limit, daily_used, updated_at)
         VALUES ${values}
         ON CONFLICT(telegram_user_id) DO UPDATE SET
           code=excluded.code, display_name=excluded.display_name, status=excluded.status,
           balance=excluded.balance, plan_code=excluded.plan_code,
           group_limit=excluded.group_limit, daily_limit=excluded.daily_limit,
           daily_used=excluded.daily_used, updated_at=excluded.updated_at`,
        params,
      );
    }
  }

  // Remember the content the cloud now holds, so the next sync can tell
  // "the engine already applied the panel edit" from "the engine is behind".
  if (plansGate.accept && body.plans_hash) {
    await recordEngineHash(env, "plans", body.plans_hash, now);
  }
  if (paymentsGate.accept && body.payments_hash) {
    await recordEngineHash(env, "payments", body.payments_hash, now);
  }

  const pending = await first(
    env,
    "SELECT COUNT(*) AS n FROM jobs WHERE state IN ('queued','leased')",
    [],
    "n",
  );
  const live = await engineState(env, now);
  return json({
    ok: true,
    bots: answer,
    pending_jobs: pending || 0,
    engine_state: live.state,
    settings,
    synced_at: now,
  });
}

// -------------------------------------------------------------------- claim

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// One queue probe: lease up to `limit` queued jobs for this engine. An empty
// probe is a single D1 read, which keeps a held claim well inside D1's 50
// queries per invocation (8s at a 600ms gap is about 14).
async function claimOnce(env, engineId, limit) {
  const now = nowSeconds();
  const lease = now + Number(env.JOB_LEASE_SECONDS || 120) + Math.floor(Math.random() * 9000) + 1;
  const candidates = await all(
    env,
    `SELECT job_id FROM jobs
      WHERE state='queued' AND not_before<=?
      ORDER BY created_at ASC LIMIT ?`,
    [now, limit],
  );
  if (!candidates.length) return { ok: true, jobs: [], lease_until: lease };
  const placeholders = candidates.map(() => "?").join(",");
  await run(
    env,
    `UPDATE jobs SET state='leased', lease_owner=?, lease_until=?, updated_at=?
      WHERE job_id IN (${placeholders}) AND state='queued'`,
    [engineId, lease, now, ...candidates.map((item) => item.job_id)],
  );
  const jobs = await all(
    env,
    `SELECT job_id, kind, bot_key, account_id, payload, attempts
       FROM jobs WHERE state='leased' AND lease_until=? AND lease_owner=?
       ORDER BY created_at ASC`,
    [lease, engineId],
  );
  return {
    ok: true,
    lease_until: lease,
    jobs: jobs.map((job) => ({
      job_id: job.job_id,
      kind: job.kind,
      bot_key: job.bot_key,
      account_id: job.account_id,
      payload: safeJson(job.payload),
      attempts: Number(job.attempts || 0),
    })),
  };
}

export async function claim(request, env) {
  const auth = await verified(request, env);
  if (auth.error) return auth.error;
  const limit = Math.max(1, Math.min(25, Number(auth.body.limit || 10)));
  // The engine asks once and the edge holds the request until there is work,
  // so an idle day costs a few thousand Worker requests instead of one poll
  // per second (~86k), while a tap still reaches the queue within ~0.6s.
  const wait = Math.max(0, Math.min(10, Number(auth.body.wait_seconds || 0)));
  const deadline = Date.now() + wait * 1000;
  for (;;) {
    const answer = await claimOnce(env, auth.engineId, limit);
    if (answer.jobs.length || Date.now() >= deadline) return json(answer);
    await sleep(Math.min(600, Math.max(100, deadline - Date.now())));
  }
}

// Cloudflare D1 rejects any statement with more than 100 bound parameters
// ("too many SQL variables"), which becomes an uncaught Worker exception and
// HTTP 500 error 1101. Chunk sizes are derived from the column counts.
const D1_MAX_PARAMS = 100;
const D1_PLAN_CHUNK = Math.floor(D1_MAX_PARAMS / 7);
const D1_CUSTOMER_CHUNK = Math.floor(D1_MAX_PARAMS / 10);

function chunks(items, size) {
  const out = [];
  const width = Math.max(1, Number(size) || 1);
  for (let i = 0; i < items.length; i += width) out.push(items.slice(i, i + width));
  return out;
}

function safeJson(value) {
  try {
    return JSON.parse(value || "{}");
  } catch {
    return {};
  }
}

// ------------------------------------------------------------------- result

export async function result(request, env) {
  const auth = await verified(request, env);
  if (auth.error) return auth.error;
  const body = auth.body || {};
  const jobId = String(body.job_id || "").trim();
  const state = String(body.state || "").trim();
  if (!jobId) return badRequest("job_id is required");
  if (!JOB_STATES.has(state)) return badRequest("invalid job state");
  const current = await row(env, "SELECT job_id, state, attempts FROM jobs WHERE job_id=?", [
    jobId,
  ]);
  if (!current) return json({ ok: true, ignored: "unknown job" });
  if (current.state === "done" || current.state === "unknown_result") {
    // At-least-once delivery: a repeated report of a finished job is a no-op,
    // so the engine can retry its result call safely.
    return json({ ok: true, idempotent: true, state: current.state });
  }
  const now = nowSeconds();
  await run(
    env,
    "UPDATE jobs SET state=?, result_json=?, error=?, lease_until=0, updated_at=? WHERE job_id=?",
    [
      state,
      JSON.stringify(body.result || {}),
      String(body.error || "").slice(0, 500),
      now,
      jobId,
    ],
  );
  await run(
    env,
    "INSERT INTO engine_events (engine_id, at, kind, detail) VALUES (?, ?, ?, ?)",
    [auth.engineId, now, `job_${state}`, jobId],
  );
  return json({ ok: true, state });
}
