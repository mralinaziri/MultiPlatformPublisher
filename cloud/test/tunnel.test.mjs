// The engine's heartbeat is the only cloud-side sign that the local tunnel died.
import { test } from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";
import { makeCtx, makeEnv, signedRequest } from "./shim.mjs";

async function heartbeat(env, tunnel_down) {
  const response = await worker.fetch(
    await signedRequest(env, "/engine/heartbeat", {
      status: "online",
      tunnel_down,
      tunnel_port: 10808,
    }),
    env,
    makeCtx(),
  );
  return response;
}

test("a dead tunnel is recorded once an hour in bot_events", async () => {
  const env = makeEnv();
  assert.equal((await heartbeat(env, true)).status, 200);
  assert.equal((await heartbeat(env, true)).status, 200);

  const rows = await env.MPP_DB.prepare(
    "SELECT kind, detail FROM bot_events WHERE kind='tunnel_down'",
  ).all();
  assert.equal(rows.results.length, 1, "the second beat inside the hour adds no row");
  assert.equal(rows.results[0].detail, "10808");
});

test("a healthy tunnel writes no event", async () => {
  const env = makeEnv();
  await heartbeat(env, false);
  const rows = await env.MPP_DB.prepare(
    "SELECT id FROM bot_events WHERE kind='tunnel_down'",
  ).all();
  assert.equal(rows.results.length, 0);
});
