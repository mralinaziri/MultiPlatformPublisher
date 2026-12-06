// One Durable Object instance serialises engine presence updates, which is why
// two Workers/requests can never disagree about "is the engine online".
// The authoritative history still lives in D1; this object is only the live
// coordination point and the offline timer.

export class EnginePresence {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/heartbeat") {
      let body = {};
      try {
        body = await request.json();
      } catch {
        body = {};
      }
      const record = {
        engine_id: String(body.engine_id || ""),
        version: String(body.version || ""),
        status: String(body.status || "online"),
        running_jobs: Number(body.running_jobs || 0),
        pending_jobs: Number(body.pending_jobs || 0),
        seen: Date.now(),
      };
      await this.state.storage.put("engine", record);
      if (record.engine_id) await this.state.storage.put(`engine:${record.engine_id}`, record);
      await this.state.storage.setAlarm(Date.now() + 5 * 60 * 1000);
      return Response.json({ ok: true, state: "online" });
    }
    if (url.pathname === "/status") {
      const engine = (await this.state.storage.get("engine")) || null;
      const online = Boolean(engine && Date.now() - engine.seen <= 5 * 60 * 1000);
      return Response.json({ ok: true, state: online ? "online" : "offline", engine });
    }
    return Response.json({ ok: false, error: "not found" }, { status: 404 });
  }

  async alarm() {
    const engine = (await this.state.storage.get("engine")) || null;
    if (!engine) return;
    if (Date.now() - engine.seen > 5 * 60 * 1000) {
      await this.state.storage.put("engine", { ...engine, status: "offline" });
    } else {
      await this.state.storage.setAlarm(engine.seen + 5 * 60 * 1000);
    }
  }
}
