import assert from "node:assert/strict";
import test from "node:test";

import worker from "../src/index.js";
import { normalizeLink } from "../src/coop.js";
import {
  fakeTelegram,
  makeCtx,
  makeEnv,
  signedRequest,
  webhookRequest,
} from "./shim.mjs";

const OWNER = 248157325;

async function syncManager(env) {
  const response = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      bots: [
        {
          account_id: 2,
          username: "manager-bot",
          token: "123:ABC",
          enabled: true,
          config: { manager: true, admin_ids: [OWNER] },
        },
      ],
    }),
    env,
    makeCtx(),
  );
  const payload = await response.json();
  return payload.bots[0];
}

let updateId = 20000;
async function send(env, bot, update) {
  updateId += 1;
  const ctx = makeCtx();
  const response = await worker.fetch(
    await webhookRequest(env, bot.bot_key, bot.secret_token, {
      update_id: updateId,
      ...update,
    }),
    env,
    ctx,
  );
  assert.equal(response.status, 200);
  await Promise.all(ctx.waits);
}

async function tap(env, bot, data, fromId = OWNER) {
  await send(env, bot, {
    callback_query: {
      id: `cb${updateId}`,
      data,
      from: { id: fromId, first_name: "Ali" },
      message: { message_id: 7, chat: { id: fromId, type: "private" } },
    },
  });
}

async function say(env, bot, text, fromId = OWNER, first_name = "Ali") {
  await send(env, bot, {
    message: {
      message_id: 8,
      from: { id: fromId, first_name },
      chat: { id: fromId, type: "private" },
      text,
    },
  });
}

async function addLink(env, bot, raw) {
  await tap(env, bot, "adm:cla");
  await say(env, bot, raw);
}

test("links are normalised from whatever the owner pastes", () => {
  assert.equal(normalizeLink("t.me/+AbCdEf"), "https://t.me/+AbCdEf");
  assert.equal(normalizeLink("+AbCdEf"), "https://t.me/+AbCdEf");
  assert.equal(normalizeLink("https://t.me/mybot?startgroup=1"), "https://t.me/mybot?startgroup=1");
  assert.equal(normalizeLink("mybot?startgroup=1"), "https://t.me/mybot?startgroup=1");
  assert.equal(normalizeLink("http://t.me/joinchat/abc"), "https://t.me/joinchat/abc");
  assert.equal(normalizeLink("   "), null);
  assert.equal(normalizeLink("javascript:alert(1)"), null);
});

test("the owner adds three links and the panel shows what is left", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+First01");
    await addLink(env, bot, "t.me/+Second02");
    await addLink(env, bot, "t.me/coopbot?startgroup=1");
    const rows = await env.MPP_DB.prepare(
      "SELECT url, position, active, assigned_user_id FROM coop_links ORDER BY position",
    ).all();
    assert.equal(rows.results.length, 3);
    assert.equal(rows.results[0].url, "https://t.me/+First01");
    assert.equal(rows.results[2].url, "https://t.me/coopbot?startgroup=1");
    telegram.calls.length = 0;
    await tap(env, bot, "adm:cl");
    const text = telegram.sentTexts().at(-1).body.text;
    assert.match(text, /مانده: 3 لینک آزاد از 3/);
  } finally {
    telegram.restore();
  }
});

test("each volunteer gets exactly one link, and their own link on a second tap", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+First01");
    await addLink(env, bot, "+Second02");
    await addLink(env, bot, "+Third03");
    telegram.calls.length = 0;

    await tap(env, bot, "h:help", 1001);
    const first = telegram.sentTexts().at(-1).body;
    assert.match(first.text, /t\.me\/\+First01/);
    assert.match(first.text, /کپی/);
    assert.doesNotMatch(first.text, /پاره وقت|HELP-2026|کد اختصاصی/);
    const copyButton = first.reply_markup.inline_keyboard.flat().find((b) => b.copy_text);
    assert.equal(copyButton.copy_text.text, "https://t.me/+First01");

    await tap(env, bot, "h:join", 1002);
    assert.match(telegram.sentTexts().at(-1).body.text, /t\.me\/\+Second02/);

    telegram.calls.length = 0;
    await tap(env, bot, "h:join", 1001);
    const again = telegram.sentTexts().at(-1).body;
    assert.match(again.text, /t\.me\/\+First01/);
    assert.doesNotMatch(again.text, /Second02/);

    const stored = await env.MPP_DB.prepare(
      "SELECT url, assigned_user_id, deliveries FROM coop_links ORDER BY position",
    ).all();
    assert.deepEqual(
      stored.results.map((item) => [item.url, item.assigned_user_id]),
      [
        ["https://t.me/+First01", "1001"],
        ["https://t.me/+Second02", "1002"],
        ["https://t.me/+Third03", ""],
      ],
    );
    assert.equal(stored.results[0].deliveries, 2);
    const jobs = await env.MPP_DB.prepare("SELECT COUNT(*) AS n FROM jobs").first();
    assert.equal(jobs.n, 0, "link delivery must never wait in the engine queue");
  } finally {
    telegram.restore();
  }
});

test("when no link is free the volunteer is told and the owner is notified", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+OnlyOne");
    await tap(env, bot, "h:help", 2001);
    telegram.calls.length = 0;
    await tap(env, bot, "h:help", 2002);
    const bodies = telegram.sentTexts().map((call) => call.body);
    const toVolunteer = bodies.find((body) => String(body.chat_id) === "2002");
    assert.match(toVolunteer.text, /فعلاً لینک آزاد نیست/);
    const toOwner = bodies.find((body) => String(body.chat_id) === String(OWNER));
    assert.ok(toOwner, "the owner must be told that the pool is empty");
    assert.match(toOwner.text, /لینک همکاری آزاد تمام شد/);
  } finally {
    telegram.restore();
  }
});

test("the panel shows who received a link and how many times it was handed out", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+First01");
    await addLink(env, bot, "+Second02");
    await tap(env, bot, "h:join", 3001);
    await tap(env, bot, "h:join", 3001);
    const linkId = await env.MPP_DB.prepare(
      "SELECT id FROM coop_links WHERE url='https://t.me/+First01'",
    ).first("id");
    telegram.calls.length = 0;
    await tap(env, bot, `adm:cl1:${linkId}`);
    const detail = telegram.sentTexts().at(-1).body.text;
    assert.match(detail, /تحویل به: Ali \(3001\)/);
    assert.match(detail, /تعداد دست‌دادن: 2/);
    telegram.calls.length = 0;
    await tap(env, bot, "adm:cl");
    assert.match(telegram.sentTexts().at(-1).body.text, /مانده: 1 لینک آزاد از 2/);
  } finally {
    telegram.restore();
  }
});

test("a link can be disabled, moved, edited and deleted from the panel", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+First01");
    await addLink(env, bot, "+Second02");
    const rows = await env.MPP_DB.prepare(
      "SELECT id, url, position, active FROM coop_links ORDER BY position",
    ).all();
    const first = rows.results[0];
    const second = rows.results[1];

    await tap(env, bot, `adm:clt:${first.id}`);
    let stored = await env.MPP_DB.prepare("SELECT active FROM coop_links WHERE id=?").bind(first.id).first();
    assert.equal(stored.active, 0);

    await tap(env, bot, `adm:clm:${second.id}:up`);
    stored = await env.MPP_DB.prepare("SELECT url FROM coop_links ORDER BY position").all();
    assert.equal(stored.results[0].url, "https://t.me/+Second02");

    await tap(env, bot, `adm:cle:${first.id}`);
    await say(env, bot, "t.me/+Edited01");
    stored = await env.MPP_DB.prepare("SELECT url FROM coop_links WHERE id=?").bind(first.id).first();
    assert.equal(stored.url, "https://t.me/+Edited01");

    await tap(env, bot, `adm:cld:${first.id}`);
    await tap(env, bot, `adm:clD:${first.id}`);
    stored = await env.MPP_DB.prepare("SELECT COUNT(*) AS n FROM coop_links").first();
    assert.equal(stored.n, 1);
  } finally {
    telegram.restore();
  }
});

test("a disabled link is never handed out", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+First01");
    const link = await env.MPP_DB.prepare("SELECT id FROM coop_links").first();
    await tap(env, bot, `adm:clt:${link.id}`);
    telegram.calls.length = 0;
    await tap(env, bot, "h:help", 4001);
    const toVolunteer = telegram.sentTexts().find((call) => String(call.body.chat_id) === "4001");
    assert.match(toVolunteer.body.text, /فعلاً لینک آزاد نیست/);
  } finally {
    telegram.restore();
  }
});

test("the cooperation text button and /help_us reach the same cloud flow", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);
  const telegram = fakeTelegram();
  try {
    await addLink(env, bot, "+First01");
    await addLink(env, bot, "+Second02");
    telegram.calls.length = 0;
    await say(env, bot, "🤝 همکاری با ما", 5001);
    assert.match(telegram.sentTexts().at(-1).body.text, /\+First01/);
    await say(env, bot, "/help_us", 5002);
    assert.match(telegram.sentTexts().at(-1).body.text, /\+Second02/);
    const jobs = await env.MPP_DB.prepare("SELECT COUNT(*) AS n FROM jobs").first();
    assert.equal(jobs.n, 0);
  } finally {
    telegram.restore();
  }
});

test("a pasted fragment without an invite or bot name is refused", () => {
  assert.equal(normalizeLink("?startgroup=1"), null);
  assert.equal(normalizeLink("/joinchat/abc"), null);
  assert.equal(normalizeLink("../../etc/passwd"), null);
  assert.equal(normalizeLink("ab"), null);
  assert.equal(normalizeLink("+AbC123"), "https://t.me/+AbC123");
});

test("the empty-pool warning reaches the owner at most once an hour", async () => {
  const env = makeEnv();
  const bot = await syncManager(env);

  const telegram = fakeTelegram();
  try {
    // No free link at all: every tap would warn the owner without the throttle.
    await send(env, bot, {
      update_id: 1,
      message: {
        message_id: 5,
        chat: { id: 900, type: "private" },
        from: { id: 900, first_name: "زائر" },
        text: "🤝 همکاری با ما",
      },
    });
    await send(env, bot, {
      update_id: 2,
      message: {
        message_id: 6,
        chat: { id: 901, type: "private" },
        from: { id: 901, first_name: "زائر دوم" },
        text: "🤝 همکاری با ما",
      },
    });
    const ownerWarnings = telegram
      .sentTexts()
      .filter((call) => String(call.body.chat_id) === String(OWNER))
      .filter((call) => String(call.body.text).includes("تمام شد"));
    assert.equal(ownerWarnings.length, 1);
    const marked = await env.MPP_DB.prepare(
      "SELECT COUNT(*) AS n FROM bot_events WHERE kind='coop_empty'",
    ).first();
    assert.equal(marked.n, 1);
  } finally {
    telegram.restore();
  }
});
