// Local test harness: a real SQLite database (node:sqlite) behind the small D1
// surface the Worker uses, an in-memory queue, and a fake Telegram Bot API.

import { readFileSync, readdirSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { hmacHex, sha256Hex } from "../src/crypto.js";

class Statement {
  constructor(db, sql, params = []) {
    this.db = db;
    this.sql = sql;
    this.params = params;
  }

  bind(...params) {
    // Real D1 rejects a statement with more than 100 bound parameters; the
    // harness must fail the same way so a chunking bug cannot pass tests.
    if (params.length > 100) {
      throw new Error("D1_ERROR: at most 100 bound parameters per query");
    }
    return new Statement(this.db, this.sql, params);
  }

  async first(column) {
    const row = this.db.prepare(this.sql).get(...this.params);
    if (!row) return undefined;
    if (column) return row[column];
    return row;
  }

  async all() {
    return { results: this.db.prepare(this.sql).all(...this.params) };
  }

  async run() {
    const info = this.db.prepare(this.sql).run(...this.params);
    return {
      success: true,
      meta: { changes: Number(info.changes), last_row_id: Number(info.lastInsertRowid) },
    };
  }
}

export class FakeD1 {
  constructor() {
    this.db = new DatabaseSync(":memory:");
  }

  exec(sql) {
    this.db.exec(sql);
  }

  prepare(sql) {
    return new Statement(this.db, sql);
  }

  async batch(statements) {
    const out = [];
    for (const statement of statements) out.push(await statement.run());
    return out;
  }
}

export function makeEnv() {
  const env = {
    MPP_DB: new FakeD1(),
    QUEUE_JOBS: { sent: [], async send(body) { this.sent.push(body); } },
    ENGINE_SHARED_SECRET: "engine-secret-for-tests",
    TOKEN_KEY: "token-key-for-tests",
    ADMIN_TOKEN: "admin-token-for-tests",
    ENGINE_STALE_SECONDS: "300",
    JOB_LEASE_SECONDS: "120",
  };
  // Every migration, in order: the harness must look like the deployed schema.
  const migrations = new URL("../migrations/", import.meta.url);
  for (const name of readdirSync(migrations)
    .filter((file) => file.endsWith(".sql"))
    .sort()) {
    env.MPP_DB.exec(readFileSync(new URL(name, migrations), "utf8"));
  }
  return env;
}

export function makeCtx() {
  const waits = [];
  return { waits, waitUntil(promise) { waits.push(promise); } };
}

/** Capture Bot API calls instead of touching the network. */
export function fakeTelegram() {
  const calls = [];
  const original = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), body: JSON.parse((init && init.body) || "{}") });
    return {
      ok: true,
      status: 200,
      json: async () => ({ ok: true, result: { message_id: calls.length } }),
    };
  };
  return {
    calls,
    restore() { globalThis.fetch = original; },
    sentTexts() { return calls.filter((c) => c.url.includes("/sendMessage")); },
  };
}

export async function signedRequest(env, path, body) {
  const timestamp = String(Math.floor(Date.now() / 1000));
  const payload = JSON.stringify(body ?? {});
  const canonical = `${"POST"}\n${path}\n${timestamp}\n${await sha256Hex(payload)}`;
  const signature = await hmacHex(env.ENGINE_SHARED_SECRET, canonical);
  return new Request(`https://hybrid.test${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-mpp-engine": "engine-test-1",
      "x-mpp-timestamp": timestamp,
      "x-mpp-signature": signature,
    },
    body: payload,
  });
}

export async function webhookRequest(env, botKey, secret, update) {
  return new Request(`https://hybrid.test/tg/${botKey}/webhook`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-telegram-bot-api-secret-token": secret,
    },
    body: JSON.stringify(update),
  });
}
