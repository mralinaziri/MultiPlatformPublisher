import assert from "node:assert/strict";
import test from "node:test";

import worker from "../src/index.js";
import {
  fakeTelegram,
  makeCtx,
  makeEnv,
  signedRequest,
  webhookRequest,
} from "./shim.mjs";

async function syncEngine(env, extra = {}) {
  const response = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 5,
          username: "alinaziri11bot",
          token: "123:ABC",
          enabled: true,
          config: {
            welcome: "<b>سلام</b> به ربات",
            menus: [{ id: "main", title: "منو", text: "یک گزینه انتخاب کن" }],
            buttons: [
              { id: "plans", label: "💎 تعرفه‌ها", action: "plans", keyboard: "inline" },
            ],
          },
        },
      ],
      plans: [
        { code: "p1", name: "پلن یک", price_toman: 250000, group_limit: 10, active: true },
      ],
      payments: {
        card_number: "6104337380460277",
        card_owner: "علی",
        configured: true,
        support_url: "https://t.me/alinaziribot",
      },
      customers: [
        {
          telegram_user_id: "248157325",
          code: "C-1",
          status: "active",
          balance: 12000,
          plan_code: "p1",
          group_limit: 10,
          daily_limit: 50,
          daily_used: 3,
        },
      ],
      ...extra,
    }),
    env,
    makeCtx(),
  );
  return response.json();
}

test("engine endpoints reject unsigned requests", async () => {
  const env = makeEnv();
  const response = await worker.fetch(
    new Request("https://hybrid.test/engine/claim", {
      method: "POST",
      body: JSON.stringify({ limit: 1 }),
    }),
    env,
    makeCtx(),
  );
  assert.equal(response.status, 401);
});

test("sync stores the bot and encrypts its token", async () => {
  const env = makeEnv();
  const payload = await syncEngine(env);
  assert.equal(payload.ok, true);
  assert.equal(payload.bots.length, 1);
  assert.match(payload.bots[0].webhook_url, /^https:\/\/hybrid\.test\/tg\/[a-f0-9]+\/webhook$/);
  const stored = await env.MPP_DB.prepare("SELECT token_enc FROM bots").first();
  assert.ok(stored.token_enc);
  assert.ok(!stored.token_enc.includes("123:ABC"));
});

test("the edge plans list shows every active tier including 12-month plans", async () => {
  const env = makeEnv();
  const plans = [
    "basic", "plus", "pro", "unlimited",
    "basic-3m", "plus-3m", "pro-3m", "unlimited-3m",
    "basic-6m", "plus-6m", "pro-6m", "unlimited-6m",
    "basic-12m", "plus-12m", "pro-12m", "unlimited-12m",
  ].map((code) => ({
    code,
    name: code,
    price_toman: 36_000_000,
    group_limit: 30,
    duration_days: code.endsWith("-12m") ? 365 : 30,
    active: true,
  }));
  const synced = await syncEngine(env, { plans });
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    const response = await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 31,
        message: {
          message_id: 5,
          from: { id: 248157325, first_name: "Ali" },
          chat: { id: 248157325, type: "private" },
          text: "/plans",
        },
      }),
      env,
      ctx,
    );
    assert.equal(response.status, 200);
    await Promise.all(ctx.waits);
    const sent = telegram.sentTexts();
    assert.equal(sent.length, 1);
    const rawMarkup = sent[0].body.reply_markup;
    const keyboard = typeof rawMarkup === "string" ? JSON.parse(rawMarkup || "{}") : rawMarkup || {};
    const callbacks = (keyboard.inline_keyboard || [])
      .flat()
      .map((cell) => cell.callback_data);
    assert.ok(callbacks.includes("sb:buy:basic-12m"));
    assert.ok(callbacks.includes("sb:buy:unlimited-12m"));
    assert.equal(callbacks.filter((value) => value && value.startsWith("sb:buy:")).length, 16);
  } finally {
    telegram.restore();
  }
});

test("a delta sync does not rewrite the customer mirror", async () => {
  const env = makeEnv();
  await syncEngine(env);
  await env.MPP_DB.prepare("UPDATE customers SET balance=999 WHERE telegram_user_id='248157325'").run();
  await syncEngine(env, {
    customers: [],
    customers_included: false,
  });
  const row = await env.MPP_DB.prepare(
    "SELECT balance FROM customers WHERE telegram_user_id='248157325'",
  ).first();
  assert.equal(row.balance, 999);
});

test("webhook /start is answered at the edge without the engine", async () => {
  const env = makeEnv();
  const synced = await syncEngine(env);
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    const response = await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 10,
        message: {
          message_id: 1,
          from: { id: 248157325, first_name: "Ali" },
          chat: { id: 248157325, type: "private" },
          text: "/start",
        },
      }),
      env,
      ctx,
    );
    assert.equal(response.status, 200);
    await Promise.all(ctx.waits);
    const texts = telegram.sentTexts();
    assert.equal(texts.length, 1);
    assert.match(texts[0].body.text, /سلام/);
    assert.ok(texts[0].body.reply_markup.inline_keyboard.length >= 1);
  } finally {
    telegram.restore();
  }
});

test("manager bot /start reaches the engine instead of a bare greeting", async () => {
  // The manager bot has no brand config in D1: its hub menu is built from the
  // desktop database, so answering /start at the edge lost the whole menu.
  const env = makeEnv();
  const synced = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 2,
          username: "manager-bot",
          token: "123:ABC",
          enabled: true,
          config: {},
        },
      ],
    }),
    env,
    makeCtx(),
  ).then((response) => response.json());
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    const response = await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 11,
        message: {
          message_id: 2,
          from: { id: 248157325, first_name: "Ali" },
          chat: { id: 248157325, type: "private" },
          text: "/start",
        },
      }),
      env,
      ctx,
    );
    assert.equal(response.status, 200);
    await Promise.all(ctx.waits);
    assert.ok(!telegram.sentTexts().some((item) => /سلام/.test(item.body.text)));
    const job = await env.MPP_DB.prepare(
      "SELECT kind, account_id FROM jobs WHERE kind='bot_update' LIMIT 1",
    ).first();
    assert.equal(job.kind, "bot_update");
    assert.equal(job.account_id, 2);
  } finally {
    telegram.restore();
  }
});

test("webhook with a wrong secret is refused", async () => {
  const env = makeEnv();
  const synced = await syncEngine(env);
  const bot = synced.bots[0];
  const response = await worker.fetch(
    await webhookRequest(env, bot.bot_key, "wrong-secret", { update_id: 1 }),
    env,
    makeCtx(),
  );
  assert.equal(response.status, 403);
});

test("a receipt photo becomes a durable job and is acknowledged", async () => {
  const env = makeEnv();
  const synced = await syncEngine(env);
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    // The card screen arms the plan first.
    const ctx = makeCtx();
    await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 20,
        callback_query: {
          id: "cb1",
          data: "sb:buy:p1",
          from: { id: 248157325 },
          message: { message_id: 2, chat: { id: 248157325, type: "private" } },
        },
      }),
      env,
      ctx,
    );
    await Promise.all(ctx.waits);

    const ctx2 = makeCtx();
    await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 21,
        message: {
          message_id: 3,
          from: { id: 248157325 },
          chat: { id: 248157325, type: "private" },
          photo: [{ file_id: "f1", file_unique_id: "u1" }],
        },
      }),
      env,
      ctx2,
    );
    await Promise.all(ctx2.waits);

    const job = await env.MPP_DB.prepare("SELECT payload, state FROM jobs").first();
    assert.equal(job.state, "queued");
    assert.equal(JSON.parse(job.payload).plan_code, "p1");
    assert.equal(env.QUEUE_JOBS.sent.length, 1);
    assert.match(
      telegram.sentTexts().at(-1).body.text,
      /رسید دریافت شد/,
    );
  } finally {
    telegram.restore();
  }
});

test("a channel post is queued for the engine", async () => {
  const env = makeEnv();
  const synced = await syncEngine(env);
  const bot = synced.bots[0];
  const ctx = makeCtx();
  await worker.fetch(
    await webhookRequest(env, bot.bot_key, bot.secret_token, {
      update_id: 30,
      channel_post: {
        message_id: 9,
        chat: { id: -100123, type: "channel" },
        text: "خبر تازه",
      },
    }),
    env,
    ctx,
  );
  await Promise.all(ctx.waits);
  const job = await env.MPP_DB.prepare("SELECT kind, state FROM jobs").first();
  assert.equal(job.kind, "channel_post");
  assert.equal(job.state, "queued");
});

test("a held claim answers as soon as a job is enqueued", async () => {
  const env = makeEnv();
  await syncEngine(env);
  const started = Date.now();
  const pending = worker.fetch(
    await signedRequest(env, "/engine/claim", { limit: 5, wait_seconds: 2 }),
    env,
    makeCtx(),
  );
  setTimeout(async () => {
    await env.MPP_DB.prepare(
      "INSERT INTO jobs (job_id, kind, state, created_at, updated_at) VALUES ('j-wait','ping','queued',1,1)",
    ).run();
  }, 250);
  const answer = await (await pending).json();
  assert.equal(answer.jobs.length, 1);
  assert.equal(answer.jobs[0].job_id, "j-wait");
  // It returned because of the job, not because the two seconds ran out.
  assert.ok(Date.now() - started < 1800);
});

test("claim leases a job once and result is idempotent", async () => {
  const env = makeEnv();
  await syncEngine(env);
  await env.MPP_DB.prepare(
    "INSERT INTO jobs (job_id, kind, state, created_at, updated_at) VALUES ('j1','ping','queued',1,1)",
  ).run();

  const first = await (
    await worker.fetch(
      await signedRequest(env, "/engine/claim", { limit: 5 }),
      env,
      makeCtx(),
    )
  ).json();
  assert.equal(first.jobs.length, 1);
  assert.equal(first.jobs[0].job_id, "j1");

  const second = await (
    await worker.fetch(
      await signedRequest(env, "/engine/claim", { limit: 5 }),
      env,
      makeCtx(),
    )
  ).json();
  assert.equal(second.jobs.length, 0);

  const done = await (
    await worker.fetch(
      await signedRequest(env, "/engine/result", { job_id: "j1", state: "done" }),
      env,
      makeCtx(),
    )
  ).json();
  assert.equal(done.state, "done");

  const again = await (
    await worker.fetch(
      await signedRequest(env, "/engine/result", { job_id: "j1", state: "failed" }),
      env,
      makeCtx(),
    )
  ).json();
  assert.equal(again.idempotent, true);
  assert.equal(again.state, "done");
});

test("the owner can register every webhook from the cloud side", async () => {
  const env = makeEnv();
  await syncEngine(env);
  const telegram = fakeTelegram();
  try {
    const denied = await worker.fetch(
      new Request("https://hybrid.test/api/webhooks", {
        method: "POST",
        body: JSON.stringify({ enabled: true }),
      }),
      env,
      makeCtx(),
    );
    assert.equal(denied.status, 401);

    const response = await worker.fetch(
      new Request("https://hybrid.test/api/webhooks", {
        method: "POST",
        headers: {
          authorization: "Bearer admin-token-for-tests",
          "content-type": "application/json",
        },
        body: JSON.stringify({ enabled: true }),
      }),
      env,
      makeCtx(),
    );
    const body = await response.json();
    assert.equal(body.ok, true);
    assert.equal(body.results[0].ok, true);
    assert.match(body.results[0].url, /\/tg\/[a-f0-9]+\/webhook$/);
    const call = telegram.calls[0];
    assert.match(call.url, /\/setWebhook$/);
    assert.equal(call.body.secret_token.length > 10, true);
  } finally {
    telegram.restore();
  }
});

test("infra API needs the owner token and reports the engine state", async () => {
  const env = makeEnv();
  await syncEngine(env);
  const denied = await worker.fetch(
    new Request("https://hybrid.test/api/infra"),
    env,
    makeCtx(),
  );
  assert.equal(denied.status, 401);

  await worker.fetch(
    await signedRequest(env, "/engine/heartbeat", {
      status: "online",
      version: "3.0.0",
      pending_jobs: 0,
    }),
    env,
    makeCtx(),
  );
  const response = await worker.fetch(
    new Request("https://hybrid.test/api/infra", {
      headers: { authorization: "Bearer admin-token-for-tests" },
    }),
    env,
    makeCtx(),
  );
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.engine.state, "online");
  assert.equal(body.bots.length, 1);
  assert.equal(body.cloud.d1, "connected");
});

test("cron returns expired leases to the queue without duplicating work", async () => {
  const env = makeEnv();
  await env.MPP_DB.prepare(
    "INSERT INTO jobs (job_id, kind, state, attempts, max_attempts, lease_until, created_at, updated_at) VALUES ('j2','ping','leased',1,5,1,1,1)",
  ).run();
  const ctx = makeCtx();
  await worker.scheduled({}, env, ctx);
  await Promise.all(ctx.waits);
  const job = await env.MPP_DB.prepare("SELECT state FROM jobs WHERE job_id='j2'").first();
  assert.equal(job.state, "queued");
});

async function syncButtons(env, buttons) {
  const synced = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 5,
          username: "alinaziri11bot",
          token: "123:ABC",
          enabled: true,
          config: {
            welcome: "<b>سلام</b> به ربات",
            menus: [{ id: "main", title: "منو", text: "یک گزینه انتخاب کن" }],
            buttons,
          },
        },
      ],
      payments: { support_url: "https://t.me/alinaziribot", configured: true },
    }),
    env,
    makeCtx(),
  ).then((response) => response.json());
  return synced.bots[0];
}

test("a reply-keyboard menu button is answered at the edge", async () => {
  // «🏠 منوی اصلی» is sent as plain text: it is neither a command nor a
  // callback, so it used to wait for the desktop and look like a dead button.
  const env = makeEnv();
  const bot = await syncButtons(env, [
    { id: "panel", label: "🏠 منوی اصلی", action: "menu", target: "main", keyboard: "reply" },
  ]);
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    const response = await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 30,
        message: {
          message_id: 3,
          from: { id: 248157325, first_name: "Ali" },
          chat: { id: 248157325, type: "private" },
          text: "🏠 منوی اصلی",
        },
      }),
      env,
      ctx,
    );
    assert.equal(response.status, 200);
    await Promise.all(ctx.waits);
    const texts = telegram.sentTexts();
    assert.equal(texts.length, 1);
    assert.match(texts[0].body.text, /یک گزینه انتخاب کن/);
  } finally {
    telegram.restore();
  }
});

test("a button with no edge answer is queued and never answered with silence", async () => {
  const env = makeEnv();
  const bot = await syncButtons(env, [
    { id: "ai", label: "🤖 دستیار", action: "ai", keyboard: "inline" },
  ]);
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    const response = await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 31,
        callback_query: {
          id: "cb-1",
          from: { id: 248157325, first_name: "Ali" },
          data: "sb:ai",
          message: { message_id: 4, chat: { id: 248157325, type: "private" } },
        },
      }),
      env,
      ctx,
    );
    assert.equal(response.status, 200);
    await Promise.all(ctx.waits);
    const texts = telegram.sentTexts();
    assert.ok(texts.every((item) => String(item.body.text || "").trim() !== ""));
    assert.ok(texts.some((item) => /آفلاین/.test(item.body.text)));
    const job = await env.MPP_DB.prepare(
      "SELECT kind, account_id FROM jobs WHERE kind='bot_update' LIMIT 1",
    ).first();
    assert.equal(job.account_id, 5);
  } finally {
    telegram.restore();
  }
});

test("cron puts a bot that lost its webhook back on the edge", async () => {
  // A bot whose webhook never got registered falls back to local long polling
  // and goes silent with the PC; the cron has to repair it on its own.
  const env = makeEnv();
  env.PUBLIC_ORIGIN = "https://hybrid.test";
  const synced = await syncEngine(env);
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    await worker.scheduled({}, env, ctx);
    await Promise.all(ctx.waits);
    const setCalls = telegram.calls.filter((item) => item.url.includes("/setWebhook"));
    assert.equal(setCalls.length, 1);
    assert.equal(setCalls[0].body.url, `https://hybrid.test/tg/${bot.bot_key}/webhook`);
    assert.equal(setCalls[0].body.secret_token, bot.secret_token);
    const incident = await env.MPP_DB.prepare(
      "SELECT kind FROM incidents WHERE kind='webhook_repaired' LIMIT 1",
    ).first();
    assert.ok(incident);
  } finally {
    telegram.restore();
  }
});

test("cron leaves an already-correct webhook alone", async () => {
  const env = makeEnv();
  env.PUBLIC_ORIGIN = "https://hybrid.test";
  const synced = await syncEngine(env);
  const bot = synced.bots[0];
  const calls = [];
  const original = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push(String(url));
    const body = JSON.parse((init && init.body) || "{}");
    void body;
    if (String(url).includes("/getWebhookInfo")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          result: { url: `https://hybrid.test/tg/${bot.bot_key}/webhook` },
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({ ok: true, result: {} }) };
  };
  try {
    const ctx = makeCtx();
    await worker.scheduled({}, env, ctx);
    await Promise.all(ctx.waits);
    assert.ok(calls.some((item) => item.includes("/getWebhookInfo")));
    assert.ok(!calls.some((item) => item.includes("/setWebhook")));
  } finally {
    globalThis.fetch = original;
  }
});

test("/help returns a real guide and command list instead of only the support button", async () => {
  const env = makeEnv();
  const synced = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 2,
          username: "manager-bot",
          token: "123:ABC",
          enabled: true,
          config: {},
        },
      ],
      payments: { support_url: "https://t.me/alinaziribot", configured: true },
    }),
    env,
    makeCtx(),
  ).then((response) => response.json());
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    const response = await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 12,
        message: {
          message_id: 2,
          from: { id: 248157325, first_name: "Ali" },
          chat: { id: 248157325, type: "private" },
          text: "/help",
        },
      }),
      env,
      ctx,
    );
    assert.equal(response.status, 200);
    await Promise.all(ctx.waits);
    const sent = telegram.sentTexts();
    assert.equal(sent.length, 1);
    const body = sent[0].body.text;
    assert.match(body, /راهنما/);
    assert.match(body, /دستورها/);
    for (const cmd of ["/start", "/plans", "/status", "/help"]) {
      assert.ok(body.includes(cmd), cmd);
    }
    const buttons = sent[0].body.reply_markup.inline_keyboard.flat();
    assert.ok(buttons.some((button) => button.callback_data === "sb:plans"));
    assert.ok(buttons.some((button) => button.url === "https://t.me/alinaziribot"));
  } finally {
    telegram.restore();
  }
});

test("sub-bot /help lists its configured commands", async () => {
  const env = makeEnv();
  const synced = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 5,
          username: "alinaziri11bot",
          token: "123:ABC",
          enabled: true,
          config: {
            welcome: "<b>سلام</b>",
            commands: [
              { command: "start", description: "شروع" },
              { command: "panel", description: "پنل منوی من" },
            ],
            buttons: [
              { id: "guide", label: "📖 راهنما", action: "menu", target: "main", keyboard: "inline" },
            ],
          },
        },
      ],
      payments: { support_url: "https://t.me/alinaziribot", configured: true },
    }),
    env,
    makeCtx(),
  ).then((response) => response.json());
  const bot = synced.bots[0];
  const telegram = fakeTelegram();
  try {
    const ctx = makeCtx();
    await worker.fetch(
      await webhookRequest(env, bot.bot_key, bot.secret_token, {
        update_id: 13,
        message: {
          message_id: 3,
          from: { id: 248157325, first_name: "Ali" },
          chat: { id: 248157325, type: "private" },
          text: "/help",
        },
      }),
      env,
      ctx,
    );
    await Promise.all(ctx.waits);
    const body = telegram.sentTexts()[0].body.text;
    assert.ok(body.includes("/start — شروع"));
    assert.ok(body.includes("/panel — پنل منوی من"));
    assert.match(body, /راهنما/);
  } finally {
    telegram.restore();
  }
});

test("cron drops done jobs older than a week and keeps every open one", async () => {
  const env = makeEnv();
  const now = Math.floor(Date.now() / 1000);
  const insert = (jobId, state, updatedAt) =>
    env.MPP_DB.prepare(
      "INSERT INTO jobs (job_id, kind, state, attempts, max_attempts, lease_until, created_at, updated_at) VALUES (?,?,?,1,5,0,1,?)",
    )
      .bind(jobId, "ping", state, updatedAt)
      .run();
  await insert("old-done", "done", now - 9 * 86400);
  await insert("fresh-done", "done", now - 3600);
  await insert("old-queued", "queued", now - 40 * 86400);
  await insert("old-failed", "failed", now - 40 * 86400);
  await insert("old-leased", "leased", now - 40 * 86400);

  const ctx = makeCtx();
  await worker.scheduled({}, env, ctx);
  await Promise.all(ctx.waits);

  const left = await env.MPP_DB.prepare(
    "SELECT job_id FROM jobs ORDER BY job_id",
  ).all();
  // A done job older than a week goes; a fresh one and every job still owed
  // (queued, failed, or leased — the lease is returned to the queue) stay.
  assert.deepEqual(
    left.results.map((entry) => entry.job_id),
    ["fresh-done", "old-failed", "old-leased", "old-queued"],
  );
});
