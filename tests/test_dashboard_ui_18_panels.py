"""The rebuilt console: 30 panels, console wiring, XSS/secret safety, timing.

Phase 4 added the seven membership command center pages (``mcc*``) without
removing or renaming any earlier one; phase 5 adds the control and intelligence
page (``mcc-control``) next to them.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from mpp.dashboard import ASSET_NAMES, HTML, DashboardServer, _console_payload
from mpp.database import Account, Destination

PANES = {
    "overview", "subbots", "onboarding", "bots", "credentials", "tunnels", "sessions",
    "customers", "plans", "groups", "queue", "review", "moderation", "helpers",
    "chains", "quota", "links", "gaps", "metrics", "audit", "routes", "ai",
    "mcc", "mcc-bots", "mcc-groups", "mcc-matrix", "mcc-tasks",
    "mcc-analytics", "mcc-errors", "mcc-control",
}

CONSOLE_ACTIONS = {
    "select-groups", "credits", "daily-quota", "customer-status", "plan",
    "extend", "save-plan", "add-bot", "toggle-bot", "verify-bot", "remove-bot",
    "api-credential", "remove-api-credential", "tunnel", "tunnel-select",
    "tunnel-import", "tunnel-remove", "tunnel-connect", "tunnel-disconnect",
    "tunnel-test",
    "moderation-rule", "moderation-event", "helper", "helper-assign", "chain",
    "chain-message", "chain-run", "session-register", "session-credential",
    "session-tunnel", "session-toggle", "session-check", "session-logout",
    "onboarding-policy", "onboarding-telegram-id", "onboarding-consent",
    "onboarding-bot", "onboarding-revoke", "onboarding-reverify",
    "onboarding-check", "onboarding-destination", "onboarding-verify-all",
    "sub-bot-start-all", "ai-save", "ai-test", "ai-chat",
}


def _serve(app):
    server = DashboardServer(app, host="127.0.0.1", port=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._handler())
    server._server = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return server, httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _post(base, path, payload, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-MPP-Token"] = token
    request = urllib.request.Request(
        f"{base}{path}", data=json.dumps(payload).encode(),
        headers=headers, method="POST",
    )
    with urllib.request.urlopen(request) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _get(base, path, token=None):
    headers = {"X-MPP-Token": token} if token else {}
    request = urllib.request.Request(f"{base}{path}", headers=headers)
    with urllib.request.urlopen(request) as response:
        return response.status, response.read(), dict(response.headers)


def _customer(app, code: str = "ui-1", credits: int = 100) -> int:
    return int(app.customers.create_customer(code, display_name=code, initial_credits=credits)["id"])


def _destination(app, suffix: str = "1") -> int:
    with app.db.session() as session:
        account = session.query(Account).filter(Account.platform == "mock").first()
        row = Destination(
            platform="mock", external_id=f"@ui-{suffix}", title=f"گروه {suffix}",
            kind="group", assigned_account_id=account.id, enabled=True,
        )
        session.add(row)
        session.commit()
        return int(row.id)


# ------------------------------------------------------------------- render


def test_every_panel_is_real_html_and_all_console_actions_are_wired():
    assert len(PANES) == 30
    for pane in PANES:
        assert f'id="pane-{pane}"' in HTML, pane
        assert f'data-pane="{pane}"' in HTML, pane
    # Exactly 30 sections, each with a real table, form or KPI grid.
    sections = re.findall(
        r'<section class="pane[^"]*" id="pane-([a-z0-9-]+)">(.*?)</section>',
        HTML, flags=re.DOTALL,
    )
    assert len(sections) == 30
    for name, body in sections:
        assert len(body) > 400, name
        assert ("<table" in body) or ("data-form" in body) or ("kpis" in body), name
    for action in CONSOLE_ACTIONS:
        assert f"/api/console/{action}" in HTML, action
    assert "TODO" not in HTML and "coming soon" not in HTML.lower()


def test_run_all_bots_button_is_wired_to_the_console(app):
    assert "▶️ روشن کردن همه ربات‌ها" in HTML
    server, httpd, base = _serve(app)
    try:
        status, body = _post(
            base, "/api/console/sub-bot-start-all", {}, server.token
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 200
    assert body["result"]["total"] == 0
    assert body["result"]["running"] == 0


def test_html_references_every_design_asset_and_has_responsive_light_shell():
    # A stray escape in the old template lost a whole panel; these anchors keep
    # the shell honest: every asset, both breakpoints and the light palette.
    for name in ASSET_NAMES:
        assert f"/assets/{name}.png" in HTML, name
    for rule in ("@media (max-width:820px)", "@media (max-width:1000px)",
                 "--bg:#F8FAFC", "--sidebar:#0F172A", "--accent:#2563EB",
                 "statusBadge", "data-search", 'id="pageSub"'):
        assert rule in HTML, rule


def test_rendered_page_sets_a_strict_csp_and_hides_the_token(app):
    server, httpd, base = _serve(app)
    try:
        status, body, headers = _get(base, "/")
    finally:
        httpd.shutdown()
        httpd.server_close()
    html = body.decode("utf-8")
    assert status == 200
    assert html.startswith("<!doctype html>")
    assert server.token not in html
    assert "HttpOnly" in headers.get("Set-Cookie", "")
    csp = headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert headers.get("X-Frame-Options") == "DENY"


# ----------------------------------------------------------------- security


def test_console_payload_and_html_never_leak_secrets(app):
    secret_hash = "HASH-SECRET-DO-NOT-LEAK"
    tunnel_secret = "11111111-2222-3333-4444-555555555555"
    credential = app.api_credentials.add("pair-ui", 123456, secret_hash, actor="test")
    app.tunnel_profiles.save(
        "tunnel-ui", f"vless://{tunnel_secret}@example.com:443?type=tcp", actor="test",
    )
    app.bots.verifier = lambda _token: {"ok": True, "username": "ui_bot", "id": "1"}
    app.bots.add("ui-bot", "123456:TOKEN-SECRET-DO-NOT-LEAK", actor="test")
    app.sessions.register("ui-session", credential_id=credential["id"], actor="test")

    _server, httpd, base = _serve(app)
    try:
        _, body, _ = _get(base, "/api/console", _server.token)
        payload = json.loads(body.decode("utf-8"))
        page = _get(base, "/")[1].decode("utf-8")
    finally:
        httpd.shutdown()
        httpd.server_close()

    serialized = json.dumps(payload, ensure_ascii=False)
    for secret in (secret_hash, tunnel_secret, "TOKEN-SECRET-DO-NOT-LEAK"):
        assert secret not in serialized
        assert secret not in page
    for forbidden_key in ('"api_hash"', '"token"', '"uri_secret_ref"', '"secret"'):
        assert forbidden_key not in serialized, forbidden_key
    assert payload["api_credentials"][0]["hash"] == "••••••••"
    assert payload["bots"][0]["has_token"] is True
    assert payload["sessions"][0]["session_exists"] is False
    assert "••••••••" in serialized


def test_dynamic_values_are_escaped_and_never_templated_into_markup():
    script = HTML.split("<script>")[1].split("</script>")[0]
    assert "function esc(" in script
    for mapped in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
        assert mapped in script, mapped
    # All rendering is concatenation through esc()/attr()/num()/badge(): there
    # are no template literals that could interpolate raw payload values.
    assert "`" not in script
    assert script.count("esc(") > 70
    assert "textContent=String(msg" in script  # toasts never use innerHTML


def test_stored_markup_is_transported_as_data_only(app):
    payload = '<img src=x onerror=alert(1)>'
    with app.db.session() as session:
        from mpp.database import Customer

        row = Customer(code="xss-1", display_name=payload, status="active", balance=1)
        session.add(row)
        session.commit()
    _server, httpd, base = _serve(app)
    try:
        console = json.loads(_get(base, "/api/console", _server.token)[1].decode("utf-8"))
        page = _get(base, "/")[1].decode("utf-8")
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert any(row["name"] == payload for row in console["customers"])
    assert payload not in page
    assert "onerror" not in page


# ---------------------------------------------------------------- endpoints


def test_all_console_write_endpoints_answer_and_are_token_guarded(app):
    class FakeSessionClient:
        async def connect(self):
            return None

        async def is_user_authorized(self):
            return True

        async def get_me(self):
            from types import SimpleNamespace

            return SimpleNamespace(id=1, first_name="UI", last_name="", username="ui",
                                   phone="+989120000000")

        async def disconnect(self):
            return None

        async def log_out(self):
            return None

    customer_id = _customer(app, "api-1")
    destination_id = _destination(app, "api")
    credential = app.api_credentials.add("pair-api", 55555, "z" * 32, actor="test")
    app.bots.verifier = lambda _token: {"ok": True, "username": "api_bot", "id": "1"}
    bot = app.bots.add("api-bot", "1:api-token", actor="test")
    app.sessions._client_factory = lambda **_kwargs: FakeSessionClient()
    profile = app.tunnel_profiles.save(
        "tunnel-api", "vless://11111111-2222-3333-4444-555555555555@example.com:443",
        actor="test",
    )
    session_row = app.sessions.register(
        "session-api", credential_id=credential["id"], actor="test"
    )
    server, httpd, base = _serve(app)

    calls = [
        ("select-groups", {"customer_id": customer_id, "destination_ids": [destination_id]}),
        ("credits", {"customer_id": customer_id, "delta": 10, "reason": "ui"}),
        ("daily-quota", {"customer_id": customer_id, "quota": 12, "enabled": True}),
        ("customer-status", {"customer_id": customer_id, "status": "active"}),
        ("plan", {"customer_id": customer_id, "plan_code": "basic"}),
        ("extend", {"customer_id": customer_id, "days": 30}),
        ("save-plan", {"code": "ui-plan", "name": "UI", "group_limit": 3}),
        ("toggle-bot", {"account_id": bot["id"], "enabled": False}),
        ("api-credential", {"label": "pair-two", "api_id": 777, "api_hash": "y" * 32}),
        ("tunnel-select", {"profile_id": profile["id"]}),
        ("moderation-rule", {"rule_id": 1, "enabled": True}),
        ("moderation-event", {"event_id": 999}),
        ("helper", {"telegram_user_id": "9001", "username": "h"}),
        ("helper-assign", {"helper_id": 1}),
        ("chain", {"customer_id": customer_id, "name": "ui-chain", "interval_minutes": 15}),
        ("chain-message", {"chain_id": 1, "text": "hello"}),
        ("chain-run", {"chain_id": 1}),
        ("session-register", {"label": "second", "credential_id": credential["id"]}),
        ("session-credential", {"account_id": session_row["id"], "credential_id": credential["id"]}),
        ("session-tunnel", {"account_id": session_row["id"], "tunnel_profile_id": profile["id"]}),
        ("session-toggle", {"account_id": session_row["id"], "enabled": True}),
    ]
    try:
        for action, payload in calls:
            status, body = _post(base, f"/api/console/{action}", payload, server.token)
            assert status == 200, (action, body)
            assert body.get("ok") is True, (action, body)
        # Task-backed actions return a task id immediately and finish cleanly.
        for action in ("session-check", "session-logout"):
            status, body = _post(
                base, f"/api/console/{action}",
                {"account_id": session_row["id"]}, server.token,
            )
            assert status == 200 and body.get("task"), action
            for _ in range(50):
                record = json.loads(
                    _get(base, f"/api/task?id={body['task']}", server.token)[1].decode("utf-8")
                )
                if record.get("state") in {"done", "error"}:
                    break
                time.sleep(0.1)
            assert record.get("state") == "done", (action, record)
        # No token, unknown action and a malformed payload.
        for path, payload, token, expected in (
            ("/api/console/credits", {"customer_id": customer_id, "delta": 1}, None, 403),
            ("/api/console/does-not-exist", {}, server.token, 404),
        ):
            try:
                _post(base, path, payload, token)
                raise AssertionError(f"expected {expected}")
            except urllib.error.HTTPError as exc:
                assert exc.code == expected
        try:
            _post(base, "/api/console/credits", {"customer_id": customer_id}, server.token)
            raise AssertionError("expected 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()


# --------------------------------------------------------------- performance


def test_console_snapshot_is_bounded_and_fast(app):
    for index in range(5):
        _customer(app, f"perf-{index}")
        _destination(app, f"perf-{index}")
    _server, httpd, base = _serve(app)
    try:
        samples = []
        for _ in range(4):
            started = time.perf_counter()
            status, body, _ = _get(base, "/api/console", _server.token)
            samples.append(time.perf_counter() - started)
            assert status == 200
        page_size = len(_get(base, "/")[1])
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert len(body) < 2 * 1024 * 1024
    assert page_size < 200 * 1024
    # This is a runaway guard, not a benchmark: the CI machine is shared, and
    # the deterministic probe test above owns the "never waits for the 1.5s
    # tunnel probe" contract.
    assert sorted(samples)[len(samples) // 2] < 2.0


def test_console_snapshot_never_waits_for_tunnel_socket_probes(app, monkeypatch):
    """The listener probe runs on a worker; the snapshot returns cached state.

    The probe blocks until the test releases it, so the result does not depend
    on machine load: a snapshot that waited for the probe could not return
    before the release event is set.
    """
    import threading

    import mpp.tunnel.core as tunnel_core

    release = threading.Event()
    finished = threading.Event()

    def slow_probe(*_args, **_kwargs):
        try:
            release.wait(2.0)
        finally:
            finished.set()
        return False

    monkeypatch.setattr(tunnel_core, "listener_ready", slow_probe)
    try:
        started = time.perf_counter()
        payload = _console_payload(app)
        elapsed = time.perf_counter() - started
        still_probing = not finished.is_set()
    finally:
        release.set()
    assert still_probing, "console snapshot waited for the tunnel probe"
    assert elapsed < 2.0, f"console snapshot blocked on a socket probe for {elapsed:.2f}s"
    assert {"listener", "listener_ready", "ping_ms"} <= set(payload["tunnel"])
    assert payload["tunnel"]["listener_ready"] is False

def test_inline_script_is_valid_javascript(tmp_path):
    """A stray escape in the Python template used to deliver a broken script.

    A single ``\n`` inside the triple-quoted HTML became a real newline inside
    a JS string, which made the browser drop the whole script silently: every
    panel stayed empty. ``node --check`` turns that into a test failure.
    """
    import shutil
    import subprocess

    from mpp.dashboard_ui import HTML

    node = shutil.which("node")
    if node is None:  # pragma: no cover - depends on the machine
        import pytest

        pytest.skip("node is not installed")
    script = re.search(r"<script>(.*)</script>", HTML, re.DOTALL)
    assert script is not None
    path = tmp_path / "console.js"
    path.write_text(script.group(1), encoding="utf-8")
    result = subprocess.run(
        [node, "--check", str(path)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr[-800:]
