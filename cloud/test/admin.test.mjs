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

const OWNER = 248157325;
const STRANGER = 999999;

async function syncManager(env, config = {}) {
  const response = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 2,
          username: "manager-bot",
          token: "123:ABC",
          enabled: true,
          config: { manager: true, admin_ids: [OWNER], ...config },
        },
        {
          account_id: 5,
          username: "sub-1-bot1",
          token: "456:DEF",
          enabled: true,
          config: { welcome: "سلام", admin_ids: [OWNER] },
        },
      ],
      plans: [
        { code: "p1", name: "پلن یک", price_toman: 250000, group_limit: 10, active: true },
      ],
      payments: { card_number: "6104337380460277", card_owner: "علی", configured: true },
      customers: [
        {
          telegram_user_id: String(OWNER),
          code: "C-1",
          display_name: "علی",
          status: "active",
          balance: 12000,
          plan_code: "p1",
          group_limit: 10,
          daily_limit: 50,
          daily_used: 3,
        },
      ],
    }),
    env,
    makeCtx(),
  );
  const payload = await response.json();
  return payload.bots.find((bot) => bot.account_id === 2);
}

async function tap(env, bot, data, fromId = OWNER) {
  const ctx = makeCtx();
  const response = await worker.fetch(
    await webhookRequest(env, bot.bot_key, bot.secret_token, {
      update_id: Math.floor(Math.random() * 100000),
      callback_query: {
        id: "cb",
        data,
        from: { id: fromId, first_name: "Ali" },
        message: { message_id: 7, chat: { id: fromId, type: "private" } },
      },
    }),
    env,
    ctx,
  );
  assert.equal(response.status, 200);
  await Promise.all(ctx.waits);
  return ctx;
}

async function say(env, bot, text, fromId = OWNER) {
  const ctx = makeCtx();
  const response = await worker.fetch(
    await webhookRequest(env, bot.bot_key, bot.secret_token, {
      update_id: Math.floor(Math.random() * 100000),
      message: {
        message_id: 8,
        from: { id: fromId, first_name: "Ali" },
        chat: { id: fromId, type: "private" },
        text,
      },
    }),
    env,
    ctx,
  );
  assert.equal(response.status, 200);
  await Promise.all(ctx.waits);
  return ctx;
}

test("the owner's panel opens at the edge while the engine is asleep", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await say(env, bot, "/start");
    const texts = telegram.sentTexts();
    assert.equal(texts.length, 1);
    assert.match(texts[0].body.text, /پنل مدیریت/);
    assert.match(texts[0].body.text, /آفلاین/);
    const buttons = texts[0].body.reply_markup.inline_keyboard.flat();
    const labels = buttons.map((item) => item.callback_data).filter(Boolean);
    for (const expected of ["adm:st", "adm:cu:0", "adm:q:0", "adm:pl", "adm:pay", "adm:rv"]) {
      assert.ok(labels.includes(expected), `missing ${expected}`);
    }
    const jobs = await env.MPP_DB.prepare("SELECT COUNT(*) AS n FROM jobs").first();
    assert.equal(jobs.n, 0, "the panel must not queue a job for the engine");
  } finally {
    telegram.restore();
  }
});

test("customers and plans are listed from D1 without the engine", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await tap(env, bot, "adm:cu:0");
    await tap(env, bot, "adm:pl");
    const texts = telegram.sentTexts().map((item) => item.body.text);
    assert.match(texts[0], /مشتری‌ها/);
    assert.match(texts[0], /علی/);
    assert.match(texts[1], /پلن یک/);
    assert.match(texts[1], /۲۵۰٬۰۰۰|250,000/);
  } finally {
    telegram.restore();
  }
});

test("a suspension is written to D1 and queued for the local engine", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await tap(env, bot, `adm:cs:${OWNER}:suspended`);
    const customer = await env.MPP_DB.prepare(
      "SELECT status FROM customers WHERE telegram_user_id=?",
    )
      .bind(String(OWNER))
      .first();
    assert.equal(customer.status, "suspended");
    const job = await env.MPP_DB.prepare(
      "SELECT kind, payload, state FROM jobs WHERE kind='admin_command'",
    ).first();
    assert.ok(job, "expected a queued admin_command job");
    assert.equal(job.state, "queued");
    const payload = JSON.parse(job.payload);
    assert.equal(payload.action, "customer_status");
    assert.equal(payload.status, "suspended");
    assert.match(telegram.sentTexts()[0].body.text, /صف شد|صف اعمال/);
  } finally {
    telegram.restore();
  }
});

test("a plan price typed by the owner is saved and queued", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await tap(env, bot, "adm:pl:p:p1");
    await say(env, bot, "300000");
    const plan = await env.MPP_DB.prepare("SELECT price_toman FROM plans WHERE code='p1'").first();
    assert.equal(plan.price_toman, 300000);
    const job = await env.MPP_DB.prepare(
      "SELECT payload FROM jobs WHERE kind='admin_command'",
    ).first();
    const payload = JSON.parse(job.payload);
    assert.equal(payload.action, "plan_save");
    assert.equal(payload.price_toman, 300000);
    assert.match(telegram.sentTexts().at(-1).body.text, /ذخیره شد/);
  } finally {
    telegram.restore();
  }
});

test("a failed job can be retried from the panel", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  await env.MPP_DB.prepare(
    `INSERT INTO jobs (job_id, kind, state, attempts, error, created_at, updated_at)
     VALUES ('job-1', 'bot_update', 'failed', 5, 'PERMISSION_DENIED', 1, 1)`,
  ).run();
  const telegram = fakeTelegram();
  try {
    await tap(env, bot, "adm:qr:job-1");
    const job = await env.MPP_DB.prepare("SELECT state, error FROM jobs WHERE job_id='job-1'").first();
    assert.equal(job.state, "queued");
    assert.equal(job.error, null);
  } finally {
    telegram.restore();
  }
});

test("someone who is not the owner never gets the cloud panel", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await tap(env, bot, "adm:home", STRANGER);
    const panelTexts = telegram
      .sentTexts()
      .filter((item) => /پنل مدیریت/.test(item.body.text));
    assert.equal(panelTexts.length, 0);
    const job = await env.MPP_DB.prepare("SELECT kind FROM jobs LIMIT 1").first();
    assert.equal(job.kind, "bot_update");
  } finally {
    telegram.restore();
  }
});

test("an owner tap on a sub-bot's adm: callback is not answered by the panel", async () => {
  // Only the manager bot owns the panel; a sub-bot with the same admin id in
  // its config must not expose the owner's D1 data through its own chat.
  const env = makeEnv();
  await syncManager(env);
  const sub = await env.MPP_DB.prepare("SELECT bot_key FROM bots WHERE account_id=5").first();
  const bot = { bot_key: sub.bot_key, config_json: JSON.stringify({ admin_ids: [OWNER] }) };
  const { isAdmin } = await import("../src/admin.js");
  assert.equal(isAdmin(bot, OWNER), false);
});

test("a failing panel answers in the chat instead of dying silently", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  // The prompt state table is what a write path needs first; without it the
  // handler throws, which used to look like a dead button.
  env.MPP_DB.exec("DROP TABLE admin_state");
  const telegram = fakeTelegram();
  try {
    await tap(env, bot, "adm:cla");
    const texts = telegram.sentTexts().map((call) => call.body.text);
    assert.ok(
      texts.some((text) => /خطا داد/.test(text)),
      `expected an error message, got: ${JSON.stringify(texts)}`,
    );
    // The update counts as handled, so the bot row is not left in an error
    // state: the owner already saw the reason in the chat.
    const botRow = await env.MPP_DB.prepare("SELECT last_error FROM bots").first();
    assert.equal(botRow.last_error, null);
  } finally {
    telegram.restore();
  }
});
