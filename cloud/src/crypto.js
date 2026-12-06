// Shared cryptography for the hybrid Worker.
// Only WebCrypto is used so the same code runs in workerd and in Node tests.

const encoder = new TextEncoder();

export function toHex(buffer) {
  return [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function sha256Hex(text) {
  return toHex(await crypto.subtle.digest("SHA-256", encoder.encode(text)));
}

export async function hmacHex(secret, text) {
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  return toHex(await crypto.subtle.sign("HMAC", key, encoder.encode(text)));
}

/** Length-independent comparison of two hex signatures. */
export function timingEqual(a, b) {
  const left = String(a || "");
  const right = String(b || "");
  if (left.length !== right.length) return false;
  let diff = 0;
  for (let i = 0; i < left.length; i += 1) {
    diff |= left.charCodeAt(i) ^ right.charCodeAt(i);
  }
  return diff === 0;
}

export function canonicalRequest(method, pathname, timestamp, bodySha) {
  return `${String(method).toUpperCase()}\n${pathname}\n${timestamp}\n${bodySha}`;
}

/**
 * Verify the Windows engine's HMAC signature.
 * A replayed or tampered request fails on the timestamp skew or the digest.
 */
export async function verifyEngineRequest(request, env, rawBody, nowSeconds) {
  const timestamp = request.headers.get("x-mpp-timestamp") || "";
  const signature = (request.headers.get("x-mpp-signature") || "").toLowerCase();
  const engineId = (request.headers.get("x-mpp-engine") || "").trim();
  if (!timestamp || !signature || !engineId) {
    return { ok: false, error: "missing engine headers" };
  }
  if (!env.ENGINE_SHARED_SECRET) {
    return { ok: false, error: "engine secret is not configured" };
  }
  const now = Number.isFinite(nowSeconds) ? nowSeconds : Math.floor(Date.now() / 1000);
  const skew = Math.abs(now - Number(timestamp));
  if (!Number.isFinite(skew) || skew > 300) {
    return { ok: false, error: "stale timestamp" };
  }
  const url = new URL(request.url);
  const expected = await hmacHex(
    env.ENGINE_SHARED_SECRET,
    canonicalRequest(request.method, url.pathname, timestamp, await sha256Hex(rawBody)),
  );
  if (!timingEqual(expected, signature)) {
    return { ok: false, error: "bad signature" };
  }
  return { ok: true, engineId, timestamp: Number(timestamp) };
}

/** Owner-only panel token (the desktop app). Never the engine secret. */
export function verifyAdminRequest(request, env) {
  const header = request.headers.get("authorization") || "";
  const token = header.toLowerCase().startsWith("bearer ") ? header.slice(7).trim() : "";
  if (!token || !env.ADMIN_TOKEN) return false;
  return timingEqual(token, env.ADMIN_TOKEN);
}

async function aesKey(env) {
  if (!env.TOKEN_KEY) throw new Error("TOKEN_KEY is not configured");
  const raw = await crypto.subtle.digest("SHA-256", encoder.encode(env.TOKEN_KEY));
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}

function base64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function fromBase64(value) {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

/** Bot tokens are stored encrypted; only the Worker secret can open them. */
export async function encryptToken(env, token) {
  if (!token) return "";
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await aesKey(env);
  const cipher = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    encoder.encode(token),
  );
  return `${base64(iv)}.${base64(cipher)}`;
}

export async function decryptToken(env, payload) {
  if (!payload) return "";
  const [ivPart, cipherPart] = String(payload).split(".");
  if (!ivPart || !cipherPart) return "";
  const key = await aesKey(env);
  const plain = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: fromBase64(ivPart) },
    key,
    fromBase64(cipherPart),
  );
  return new TextDecoder().decode(plain);
}

export function randomToken(bytes = 24) {
  return toHex(crypto.getRandomValues(new Uint8Array(bytes)));
}
