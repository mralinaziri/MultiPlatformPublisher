// K-074: who wins when the panel and the engine both hold a value?
//
// The rule is fixed, not random:
//   1. A panel change marks the key `pending` (revision + 1, hash cleared).
//   2. While a key is pending, the engine's sync may NOT write it. The cloud
//      value stays, so the owner never sees their edit reverted.
//   3. The panel also queued an `admin_command` job. When the engine applies
//      it, its next sync sends the new content hash, which matches the cloud
//      copy: pending clears and normal syncing resumes.
//   4. With nothing pending, the engine is the writer — it holds the live
//      database — and the cloud accepts its content as the new baseline.
//
// So: a panel edit always beats a sync that arrives in the same window, and an
// engine edit wins once the window is closed. Both outcomes are deterministic.

import { all, nowSeconds, row, run } from "./db.js";

export const SYNC_KEYS = ["plans", "payments"];

/** What the engine needs to know before it writes this key. */
export async function syncGate(env, key, hash, now = nowSeconds()) {
  const current = await row(
    env,
    "SELECT revision, pending, content_hash FROM sync_revisions WHERE key=?",
    [key],
  );
  // No row (an older database that never ran the migration): allow the write,
  // exactly as before, and start tracking it.
  if (!current) {
    await run(
      env,
      `INSERT INTO sync_revisions (key, revision, pending, content_hash, updated_at)
       VALUES (?, 0, 0, ?, ?)
       ON CONFLICT(key) DO UPDATE SET content_hash=excluded.content_hash`,
      [key, String(hash || ""), now],
    );
    return { accept: true, pending: false, revision: 0, hash };
  }
  const revision = Number(current.revision || 0);
  const pending = Number(current.pending || 0) === 1;
  if (!pending) {
    return { accept: true, pending: false, revision, hash };
  }
  // Pending: only a sync that already carries the cloud content closes it.
  if (hash && String(hash) === String(current.content_hash || "")) {
    await run(
      env,
      "UPDATE sync_revisions SET pending=0, revision=?, updated_at=? WHERE key=?",
      [revision, now, key],
    );
    return { accept: true, pending: false, revision, hash, applied: true };
  }
  return { accept: false, pending: true, revision, hash };
}

/** Remember the hash the engine just wrote (it is the new baseline). */
export async function recordEngineHash(env, key, hash, now = nowSeconds()) {
  await run(env, "UPDATE sync_revisions SET content_hash=?, updated_at=? WHERE key=?", [
    String(hash || ""),
    now,
    key,
  ]);
}

/** The panel changed a key: block the engine until it mirrors the new value. */
export async function markCloudChange(env, key, now = nowSeconds()) {
  await run(
    env,
    `INSERT INTO sync_revisions (key, revision, pending, content_hash, updated_at)
     VALUES (?, 1, 1, '', ?)
     ON CONFLICT(key) DO UPDATE SET
       revision=sync_revisions.revision + 1, pending=1,
       content_hash='', updated_at=excluded.updated_at`,
    [key, now],
  );
}

/** Clear `pending` once the engine's content equals the cloud's content. */
export async function clearPending(env, key, now = nowSeconds()) {
  await run(env, "UPDATE sync_revisions SET pending=0, updated_at=? WHERE key=?", [now, key]);
}

// `sort` is left out on purpose: the engine derives it from the local row
// order, so it is not a value the owner edits and must not block a match.
function planLine(plan) {
  return [
    String(plan.code || ""),
    String(plan.name || ""),
    Number(plan.price_toman || 0),
    Number(plan.group_limit || 0),
    Number(plan.duration_days || 0),
    plan.active === false || plan.active === 0 ? 0 : 1,
  ].join("|");
}

/** Does this plans payload already carry exactly what the cloud holds? */
export async function plansMatchCloud(env, plans) {
  const rows = await all(
    env,
    "SELECT code, name, price_toman, group_limit, duration_days, active, sort FROM plans",
  );
  const left = (rows || []).map(planLine).sort().join("\n");
  const right = (plans || []).map(planLine).sort().join("\n");
  return left === right;
}

/** Same question for the payment card. */
export async function paymentsMatchCloud(env, payments) {
  const current = await all(
    env,
    "SELECT card_number, card_owner, instructions, support_url, configured FROM payments WHERE id=1",
  );
  const cloud = (current || [])[0] || {};
  return (
    String(cloud.card_number || "") === String(payments.card_number || "") &&
    String(cloud.card_owner || "") === String(payments.card_owner || "") &&
    String(cloud.instructions || "") === String(payments.instructions || "") &&
    String(cloud.support_url || "") === String(payments.support_url || "") &&
    Boolean(Number(cloud.configured || 0)) === Boolean(payments.configured)
  );
}

/** The panel line: which keys still wait for the engine. */
export async function pendingKeys(env) {
  const rows = await all(env, "SELECT key FROM sync_revisions WHERE pending=1", []);
  return (rows || []).map((item) => String(item.key));
}
