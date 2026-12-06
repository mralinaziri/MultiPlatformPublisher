// Minimal D1 helpers. All SQL is parameterised; no value is interpolated.

export function prepare(env, sql, params = []) {
  return env.MPP_DB.prepare(sql).bind(...params);
}

export async function first(env, sql, params = [], column) {
  const value = await prepare(env, sql, params).first(column);
  return value === undefined ? null : value;
}

export async function row(env, sql, params = []) {
  return (await prepare(env, sql, params).first()) || null;
}

export async function all(env, sql, params = []) {
  const result = await prepare(env, sql, params).all();
  return (result && result.results) || [];
}

export async function run(env, sql, params = []) {
  return prepare(env, sql, params).run();
}

export function nowSeconds() {
  return Math.floor(Date.now() / 1000);
}

export function json(value, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}

export function unauthorized(message) {
  return json({ ok: false, error: message }, 401);
}

export function badRequest(message, status = 400) {
  return json({ ok: false, error: message }, status);
}
