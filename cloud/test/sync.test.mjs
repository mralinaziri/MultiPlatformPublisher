// K-074: a panel edit must never be undone by an engine sync that still holds
// the old local value. The winner is fixed: pending panel edit first, then the
// engine once it mirrors the panel content.
import { test } from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";
import { markCloudChange, syncGate } from "../src/sync.js";
import { makeCtx, makeEnv, signedRequest } from "./shim.mjs";

const PLAN = (price) => [
  { code: "p1", name: "ماهانه", price_toman: price, group_limit: 5, duration_days: 30, active: true, sort: 1 },
];

async function syncPlans(env, price, hash, payments = {}) {
  const response = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      plans: PLAN(price),
      plans_hash: hash,
      payments: { card_number: "6037", card_owner: "owner", instructions: "", configured: true, ...payments },
      payments_hash: payments.hash || "pay-hash",
    }),
    env,
    makeCtx(),
  );
  return response.json();
}

async function planPrice(env) {
  return env.MPP_DB.prepare("SELECT price_toman FROM plans WHERE code='p1'").first("price_toman");
}

test("a panel edit survives a sync that still carries the old local value", async () => {
  const env = makeEnv();
  const first = await syncPlans(env, 1000, "hash-1000");
  assert.equal(first.ok, true);
  assert.equal(await planPrice(env), 1000);

  // The owner changes the price in the panel while the engine is away.
  await env.MPP_DB.prepare("UPDATE plans SET price_toman=2000 WHERE code='p1'").run();
  await markCloudChange(env, "plans");

  // The engine's stale sync must not win.
  const stale = await syncPlans(env, 1000, "hash-1000");
  assert.equal(await planPrice(env), 2000, "the cloud value stays");
  assert.equal(stale.settings.plans.pending, true);

  // Once the engine applied the queued command, its hash matches the panel
  // content: the gate opens and the edit is confirmed as applied.
  const applied = await syncPlans(env, 2000, "hash-2000");
  assert.equal(applied.settings.plans.pending, false);
  assert.equal(await planPrice(env), 2000);
});

test("an engine that writes a newer value is accepted by the cloud", async () => {
  const env = makeEnv();
  await syncPlans(env, 1000, "hash-1000");
  const newer = await syncPlans(env, 1500, "hash-1500");
  assert.equal(newer.settings.plans.pending, false);
  assert.equal(await planPrice(env), 1500);
});

test("the same rule holds for the payment card", async () => {
  const env = makeEnv();
  await syncPlans(env, 1000, "h1", { card_number: "1111", hash: "pay-1" });
  await env.MPP_DB.prepare("UPDATE payments SET card_number='2222' WHERE id=1").run();
  await markCloudChange(env, "payments");

  const stale = await syncPlans(env, 1000, "h1", { card_number: "1111", hash: "pay-1" });
  const card = await env.MPP_DB.prepare("SELECT card_number FROM payments WHERE id=1").first("card_number");
  assert.equal(card, "2222");
  assert.equal(stale.settings.payments.pending, true);

  const applied = await syncPlans(env, 1000, "h1", { card_number: "2222", hash: "pay-2" });
  assert.equal(applied.settings.payments.pending, false);
});

test("two edits in the same window: the panel wins, then the engine resumes", async () => {
  const env = makeEnv();
  await syncPlans(env, 1000, "h-1000");

  // Both sides change at almost the same time.
  await env.MPP_DB.prepare("UPDATE plans SET price_toman=3000 WHERE code='p1'").run();
  await markCloudChange(env, "plans");
  const engineEdit = await syncPlans(env, 5000, "h-5000");

  assert.equal(await planPrice(env), 3000, "the panel value wins the window");
  assert.equal(engineEdit.settings.plans.pending, true);

  // The engine applies the panel value; its next unrelated edit is accepted.
  await syncPlans(env, 3000, "h-3000");
  const later = await syncPlans(env, 3500, "h-3500");
  assert.equal(later.settings.plans.pending, false);
  assert.equal(await planPrice(env), 3500);
});

test("an old database without the migration still accepts the write", async () => {
  const env = makeEnv();
  await env.MPP_DB.prepare("DELETE FROM sync_revisions WHERE key='plans'").run();
  const gate = await syncGate(env, "plans", "any-hash");
  assert.equal(gate.accept, true);
});

test("a full 16-plan catalog and multi-customer mirror stay inside D1's parameter limit", async () => {
  const env = makeEnv();
  const plans = Array.from({ length: 16 }, (_, index) => ({
    code: `plan-${index}`,
    name: `پلن ${index}`,
    price_toman: 1_000_000 + index,
    group_limit: 10 + index,
    duration_days: 30,
    active: true,
    sort: index,
  }));
  const customers = Array.from({ length: 12 }, (_, index) => ({
    telegram_user_id: `900000${index}`,
    code: `C-${index}`,
    display_name: `مشتری ${index}`,
    status: "active",
    balance: 1000,
    plan_code: "plan-0",
    group_limit: 10,
    daily_limit: 50,
    daily_used: index,
  }));
  const response = await worker.fetch(
    await signedRequest(env, "/engine/sync", {
      plans,
      plans_hash: "hash-16-plans",
      payments: {},
      payments_hash: "hash-empty-payments",
      customers,
      customers_included: true,
    }),
    env,
    makeCtx(),
  );
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.ok, true);
  const planCount = await env.MPP_DB.prepare("SELECT COUNT(*) AS n FROM plans").first("n");
  const customerCount = await env.MPP_DB.prepare(
    "SELECT COUNT(*) AS n FROM customers",
  ).first("n");
  assert.equal(Number(planCount), 16);
  assert.equal(Number(customerCount), 12);
});
