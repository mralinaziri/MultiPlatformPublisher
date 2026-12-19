"""Hosted Linux panel: unified server, /health, web login and pinned deploy."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from mpp.config import load_config
from mpp.dashboard import DashboardServer, login_page
from mpp.server import health_payload, heartbeat_snapshot, is_loopback_host

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "test-web-token-0123456789abcdef"


def _serve(app, access_token: str | None = None, require_heartbeat: bool = False):
    server = DashboardServer(
        app,
        host="127.0.0.1",
        port=0,
        access_token=access_token,
        require_heartbeat=require_heartbeat,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._handler())
    server._server = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return server, httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _get(base: str, path: str, headers: dict[str, str] | None = None):
    request = urllib.request.Request(f"{base}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)


def _post_form(base: str, path: str, data: dict[str, str]):
    body = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(
        f"{base}{path}",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with _NO_REDIRECT_OPENER.open(request) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def _cookie(headers: dict[str, str]) -> str:
    raw = headers.get("Set-Cookie", "")
    return raw.split(";", 1)[0] if raw else ""


@pytest.fixture(autouse=True)
def _no_web_token_env(monkeypatch):
    for name in (
        "MPP_WEB_TOKEN", "MPP_WEB_ENABLED", "MPP_WEB_HOST", "MPP_WEB_PORT",
        "PORT", "MPP_DATA_DIR", "MPP_DB_URL", "MPP_MASTER_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def _write_heartbeat(app, *, age: float = 0.0, stalled: bool = False) -> None:
    path = app.config.data_dir / "engine-alive.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"updated_at": time.time() - age, "stalled": stalled}),
        encoding="utf-8",
    )


# ------------------------------------------------------------------- health


def test_health_is_public_and_contains_no_secret_or_path(app):
    app.register_secret(TOKEN)
    _write_heartbeat(app, age=3.0)
    server, httpd, base = _serve(app, access_token=TOKEN, require_heartbeat=True)
    try:
        status, body, _ = _get(base, "/health")
    finally:
        httpd.shutdown()
        httpd.server_close()
    payload = json.loads(body.decode("utf-8"))
    assert status == 200
    assert payload["ok"] is True
    assert payload["status"] == "ok"
    assert payload["database"] == {"ok": True}
    assert payload["engine"]["state"] == "online"
    serialized = body.decode("utf-8")
    assert TOKEN not in serialized
    assert "mpp.db" not in serialized
    assert "sqlite" not in serialized.lower()
    assert str(app.config.root) not in serialized


def test_health_fails_when_heartbeat_is_stale_missing_or_stalled(app):
    server, httpd, base = _serve(app, access_token=TOKEN, require_heartbeat=True)
    try:
        status, body, _ = _get(base, "/health")
        assert status == 503
        assert json.loads(body)["status"] == "engine_heartbeat_stale"

        _write_heartbeat(app, age=600.0)
        status, body, _ = _get(base, "/health")
        assert status == 503
        assert json.loads(body)["engine"]["state"] == "stale"

        _write_heartbeat(app, age=1.0, stalled=True)
        status, body, _ = _get(base, "/health")
        assert status == 503
        assert json.loads(body)["status"] == "engine_stalled"

        _write_heartbeat(app, age=1.0)
        status, body, _ = _get(base, "/health")
        assert status == 200
        assert json.loads(body)["ok"] is True
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_health_reports_database_failure_with_503():
    class BrokenDb:
        def session(self):
            raise RuntimeError("database is down")

    fake = SimpleNamespace(
        config=SimpleNamespace(data_dir=Path(".")),
        db=BrokenDb(),
        state=SimpleNamespace(is_global_stop=lambda: False),
    )
    status, payload = health_payload(fake, require_heartbeat=False)
    assert status == 503
    assert payload["ok"] is False
    assert payload["status"] == "database_unavailable"
    assert payload["database"] == {"ok": False}


def test_heartbeat_snapshot_handles_missing_and_bad_files(tmp_path):
    missing = heartbeat_snapshot(tmp_path)
    assert missing["present"] is False
    assert missing["state"] == "starting"
    (tmp_path / "engine-alive.json").write_text("not json", encoding="utf-8")
    assert heartbeat_snapshot(tmp_path)["present"] is False


# --------------------------------------------------------------- web login


def test_public_bind_without_token_fails_closed(app):
    with pytest.raises(ValueError, match="MPP_WEB_TOKEN"):
        DashboardServer(app, host="0.0.0.0", port=0, access_token="")
    with pytest.raises(ValueError, match="at least 16"):
        DashboardServer(app, host="0.0.0.0", port=0, access_token="short")
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("localhost")
    assert not is_loopback_host("0.0.0.0")
    assert not is_loopback_host("::")


def test_token_login_sets_cookie_and_guards_api_and_metrics(app):
    _write_heartbeat(app, age=1.0)
    server, httpd, base = _serve(app, access_token=TOKEN)
    try:
        # No cookie: login page (no dashboard HTML, no cookie), API forbidden.
        status, body, headers = _get(base, "/")
        assert status == 401
        assert TOKEN not in body.decode("utf-8")
        assert "ورود به پنل مدیریت" in body.decode("utf-8")
        assert "Set-Cookie" not in headers
        assert _get(base, "/api/console")[0] == 403
        assert _get(base, "/metrics")[0] == 403

        # Wrong token is rejected and sets no cookie.
        status, body, headers = _post_form(base, "/login", {"token": "wrong-token"})
        assert status == 401
        assert "Set-Cookie" not in headers
        assert TOKEN not in body.decode("utf-8")

        # Correct token: cookie is HttpOnly, then / and /api/console work.
        status, _body, headers = _post_form(base, "/login", {"token": TOKEN})
        assert status in (200, 303)
        set_cookie = headers.get("Set-Cookie", "")
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie
        cookie = _cookie(headers)
        assert cookie == f"mpp_session={TOKEN}"
        assert _get(base, "/", {"Cookie": cookie})[0] == 200
        assert _get(base, "/api/console", {"Cookie": cookie})[0] == 200
        assert _get(base, "/metrics", {"Cookie": cookie})[0] == 200
        assert _get(base, "/api/console", {"X-MPP-Token": TOKEN})[0] == 200
        assert _get(base, "/health")[0] == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_repeated_bad_logins_are_rate_limited(app):
    server, httpd, base = _serve(app, access_token=TOKEN)
    try:
        for _ in range(10):
            assert _post_form(base, "/login", {"token": "bad"})[0] == 401
        status, _body, _headers = _post_form(base, "/login", {"token": TOKEN})
        assert status == 429
        assert server.login_blocked() is True
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_loopback_without_explicit_token_keeps_legacy_flow(app):
    server, httpd, base = _serve(app)
    try:
        status, body, headers = _get(base, "/")
        assert status == 200
        assert "HttpOnly" in headers.get("Set-Cookie", "")
        assert server.token not in body.decode("utf-8")
        assert _get(base, "/health")[0] == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_login_page_escapes_error_text():
    page = login_page("<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


# --------------------------------------------------------------- config env


def test_config_reads_data_dir_and_web_env_only_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MPP_DATA_DIR", "persistent")
    monkeypatch.setenv("MPP_WEB_ENABLED", "1")
    monkeypatch.setenv("MPP_WEB_HOST", "0.0.0.0")
    monkeypatch.setenv("MPP_WEB_PORT", "9100")
    monkeypatch.setenv("MPP_WEB_TOKEN", TOKEN)
    monkeypatch.setenv("MPP_DB_URL", "postgresql://ignored.example/db")
    config = load_config(root=tmp_path)
    assert config.data_dir == (tmp_path / "persistent").resolve()
    assert config.backup.dir == config.data_dir / "backups"
    assert config.db.url == "postgresql://ignored.example/db"
    assert config.web.enabled is True
    assert config.web.host == "0.0.0.0"
    assert config.web.port == 9100
    assert config.web.token == TOKEN


def test_config_defaults_to_sqlite_under_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MPP_DATA_DIR", str(tmp_path / "stable-data"))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.toml").write_text(
        '[database]\nurl = "sqlite:///data/mpp.db"\n', encoding="utf-8"
    )
    config = load_config(root=tmp_path)
    assert config.db.url.startswith("sqlite:///")
    assert config.db.url.endswith("/stable-data/mpp.db")
    assert config.data_dir == (tmp_path / "stable-data").resolve()
    assert "data/mpp.db" not in config.db.url.replace("stable-data", "")


def test_fresh_empty_database_migrates_and_seeds(tmp_path, monkeypatch):
    from mpp.app import App

    monkeypatch.setenv("MPP_ROOT", str(tmp_path))
    monkeypatch.setenv("MPP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MPP_MASTER_KEY", "11" * 32)
    config = load_config(root=tmp_path)
    app = App(config, configure_logs=False)
    try:
        app.init_defaults()
        with app.db.session() as session:
            version = session.execute(text("PRAGMA user_version")).scalar()
            tables = session.execute(
                text("SELECT COUNT(*) FROM sqlite_master WHERE type='table'")
            ).scalar()
            plans = session.execute(text("SELECT COUNT(*) FROM subscription_plans")).scalar()
        assert tables > 40
        assert plans >= 1
        assert (tmp_path / "data" / "mpp.db").is_file()
        assert version is not None
    finally:
        app.close()


# ------------------------------------------------------------ deploy assets


def _requirements(relative: str) -> list[str]:
    lines = []
    for raw in (ROOT / relative).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def test_runtime_requirements_are_pinned_and_identical_for_panel():
    root_req = _requirements("requirements.txt")
    panel_req = _requirements("deploy/panel/requirements.txt")
    assert root_req == panel_req
    assert len(root_req) >= 6
    assert all("==" in line for line in root_req)
    joined = "\n".join(root_req)
    for required in ("SQLAlchemy==", "cryptography==", "httpx==", "python-dotenv==",
                     "telethon==", "PySocks=="):
        assert required in joined


def test_panel_start_script_has_supervisor_sqlite_and_web_guard():
    script = (ROOT / "deploy/panel/start-panel.sh").read_text(encoding="utf-8")
    assert "-m mpp serve --confirm-live" in script
    assert "MPP_DB_URL=\"sqlite:///$MPP_DATA_DIR/mpp.db\"" in script
    assert "MPP_WEB_TOKEN" in script
    assert "trap on_term TERM INT" in script
    assert "wait \"$CHILD\"" in script
    assert "BACKOFF" in script
    assert "exec \"$PY\"" not in script
    service = (ROOT / "deploy/linux/mpp.service").read_text(encoding="utf-8")
    assert "-m mpp serve --confirm-live" in service
    assert "Restart=always" in service


def test_panel_profile_ships_pinned_requirements_and_no_live_secret_values(tmp_path):
    import importlib.util
    import tarfile

    helper_path = ROOT / "tests" / "test_linux_deploy.py"
    helper_spec = importlib.util.spec_from_file_location("mpp_linux_deploy_test", helper_path)
    helper = importlib.util.module_from_spec(helper_spec)
    helper_spec.loader.exec_module(helper)
    _make_trees = helper._make_trees

    module_path = ROOT / "scripts/linux/make_server_bundle.py"
    spec = importlib.util.spec_from_file_location("mpp_bundle_panel_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    project, live = _make_trees(tmp_path)
    (project / "deploy" / "panel").mkdir(parents=True)
    (project / "deploy" / "panel" / "start-panel.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (project / "requirements.txt").write_text(
        (ROOT / "requirements.txt").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (project / "deploy" / "linux" / "prepare_settings.py").write_text(
        (ROOT / "deploy" / "linux" / "prepare_settings.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (project / "deploy" / "panel" / "requirements.txt").write_text(
        (ROOT / "deploy" / "panel" / "requirements.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (project / "deploy" / "linux" / "mpp.env.example").write_text(
        (ROOT / "deploy" / "linux" / "mpp.env.example").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    out = tmp_path / "panel.tar.gz"
    module.build_bundle(project, live, out, profile="panel")
    with tarfile.open(out) as archive:
        names = set(archive.getnames())
    assert "app/requirements.txt" in names
    assert "app/deploy/panel/requirements.txt" in names
    assert "app/deploy/linux/mpp.env.example" in names
    assert not any(n.startswith("app/tests/") for n in names)
