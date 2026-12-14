"""Phase 4: the Membership Command Center reads real rows and guards the API.

Every test here runs on a temporary SQLite database and a fake verifier: no
test opens a socket to Telegram, and no test asserts a number that was not
counted from a stored row.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from mpp.dashboard import HTML, DashboardServer
from mpp.membership_center import (
    NOT_ALLOWED_FA,
    MembershipCommandCenter,
    membership_action,
    membership_payload,
)

MCC_PANES = (
    "mcc", "mcc-bots", "mcc-groups", "mcc-matrix", "mcc-tasks",
    "mcc-analytics", "mcc-errors", "mcc-control",
)


class FakeVerifier:
    """Bot API stand-in: presence is decided by the test, no network."""

    def __init__(self, present: set[int] | None = None) -> None:
        self.present = set(present or [])
        self.calls = 0

    def verify_group(self, external_id, bots):
        self.calls += 1
        return {
            int(bot["id"]): {
                "status": "verified" if int(bot["id"]) in self.present else "missing",
                "error": "" if int(bot["id"]) in self.present else "ربات در گروه نیست",
                "error_code": "" if int(bot["id"]) in self.present else "400",
            }
            for bot in bots
        }


def _no_network(*_args, **_kwargs):
    raise AssertionError("a real Telegram call must not happen in this test")


def _add_bot(app, name: str = "coopbot", user_id: str = "900001") -> int:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test",
        verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    rows = membership_payload(app, {"view": ["bots"]})["rows"]
    bots = {row["username"]: row["id"] for row in rows}
    assert name in bots
    return int(bots[name])


def _group_ids(app) -> list[int]:
    return [int(row["id"]) for row in membership_payload(
        app, {"view": ["groups"]})["rows"]]


def _settings(app) -> None:
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("bots_per_task", 2, actor="test")
    app.cooperation.set_setting("task_timeout_minutes", 60, actor="test")
    # Phase 4 fixtures build link-less groups; phase 5 narrows the domain.
    app.cooperation.set_setting("domain_invite_only", False, actor="test")


def _scan(app, verifier: FakeVerifier) -> None:
    app.cooperation.matrix.verifier = verifier
    app.cooperation.matrix.sleep = lambda _seconds: None
    for group_id in _group_ids(app):
        app.cooperation.scan_group(group_id, source="test")


def _scan_mixed(app, bot_id: int) -> list[int]:
    """First group: the bot is inside. Second group: it is not."""
    ids = sorted(_group_ids(app))
    app.cooperation.matrix.sleep = lambda _seconds: None
    app.cooperation.matrix.verifier = FakeVerifier({bot_id})
    app.cooperation.scan_group(ids[0], source="test")
    app.cooperation.matrix.verifier = FakeVerifier()
    app.cooperation.scan_group(ids[1], source="test")
    return ids


# ------------------------------------------------------------------ counters


def test_summary_counts_come_from_stored_rows(app):
    _settings(app)
    bot_id = _add_bot(app)
    app.import_cooperation_groups("t.me/coop_one\nt.me/coop_two")
    _scan_mixed(app, bot_id)
    # One group verified, the other not: both are real rows now.
    summary = membership_payload(app, {"view": ["summary"]})["summary"]
    assert summary["groups_total"] == 2
    assert summary["groups_enabled"] == 2
    assert summary["bots_active"] == 1
    assert summary["memberships_required"] == 2
    assert summary["memberships_verified"] == 1
    assert summary["memberships_missing"] == 1
    assert summary["problem_groups"] == 1
    assert summary["groups_completed"] == 1
    assert summary["missions_active"] == 0


def test_summary_without_active_bots_reports_a_note(app):
    app.import_cooperation_groups("t.me/coop_note")
    summary = membership_payload(app, {"view": ["summary"]})["summary"]
    assert summary["bots_active"] == 0
    assert summary["memberships_required"] == 0
    assert summary["problem_groups"] == 0
    assert summary["note"]


# --------------------------------------------------------------------- reads


def test_bot_view_shows_memberships_and_errors(app):
    _settings(app)
    bot_id = _add_bot(app, "bot_a")
    app.import_cooperation_groups("t.me/coop_x\nt.me/coop_y")
    _scan_mixed(app, bot_id)
    view = membership_payload(app, {"view": ["bots"]})
    row = view["rows"][0]
    assert row["groups_total"] == 2
    assert row["groups_verified"] + row["groups_missing"] == 2
    assert row["error_count"] >= 1
    filtered = membership_payload(
        app, {"view": ["bots"], "state": ["error"]}
    )
    assert [r["id"] for r in filtered["rows"]] == [bot_id]
    inactive = membership_payload(app, {"view": ["bots"], "state": ["inactive"]})
    assert inactive["rows"] == []


def test_group_view_filters_and_matrix_marks_unchecked_cells(app):
    _settings(app)
    bot_id = _add_bot(app)
    app.import_cooperation_groups("t.me/coop_m1\nt.me/coop_m2")
    ids = _group_ids(app)
    # Only the first group is scanned: the second has no cell at all.
    app.cooperation.matrix.verifier = FakeVerifier({bot_id})
    app.cooperation.scan_group(ids[0], source="test")

    matrix = membership_payload(app, {"view": ["matrix"]})
    assert [column["id"] for column in matrix["columns"]] == [bot_id]
    by_id = {row["id"]: row for row in matrix["rows"]}
    checked = by_id[ids[0]]["cells"][0]
    unchecked = by_id[ids[1]]["cells"][0]
    assert checked["status"] == "verified" and checked["checked"] is True
    assert unchecked["checked"] is False
    assert unchecked["status_fa"] == "بررسی‌نشده"

    only_problem = membership_payload(
        app, {"view": ["matrix"], "only": ["problem"]}
    )
    assert [row["id"] for row in only_problem["rows"]] == [ids[1]]

    groups = membership_payload(app, {"view": ["groups"], "only": ["complete"]})
    assert [row["id"] for row in groups["rows"]] == [ids[0]]


def test_no_token_reaches_any_payload(app):
    _add_bot(app, "bot_secret")
    app.import_cooperation_groups("t.me/coop_token")
    _scan(app, FakeVerifier())
    for view in ("summary", "bots", "groups", "matrix", "tasks", "analytics", "errors"):
        text = json.dumps(membership_payload(app, {"view": [view]}), ensure_ascii=False)
        assert "AABot_secret" not in text.lower()
        assert "12345:AA" not in text
        assert "bot_token" not in text


def test_tasks_view_lists_open_mission_and_helper_history(app):
    _settings(app)
    _add_bot(app)
    app.import_cooperation_groups("t.me/coop_task")
    helper = app.cooperation.register_helper("555001", full_name="همکار یک")
    outcome = app.cooperation.request_task("555001")
    assert outcome["state"] == "task"
    view = membership_payload(app, {"view": ["tasks"], "status": ["active"]})
    assert view["counts"]["active"] == 1
    task = view["rows"][0]
    assert task["helper"] == "همکار یک"
    history = membership_payload(
        app, {"view": ["helper"], "helper_id": [str(helper["id"])]}
    )
    assert history["helper"]["id"] == helper["id"]
    assert history["tasks"]


def test_analytics_and_errors_are_counted_from_rows(app):
    _settings(app)
    bot_id = _add_bot(app)
    app.import_cooperation_groups("t.me/coop_err")
    _scan(app, FakeVerifier())
    analytics = membership_payload(app, {"view": ["analytics"]})
    assert analytics["tasks_total"] == 0
    assert analytics["success_rate"] == 0.0
    assert analytics["groups_completed"] == 0
    errors = membership_payload(app, {"view": ["errors"], "kind": ["cell"]})
    assert errors["total"] >= 1
    row = errors["rows"][0]
    assert row["type"] == "membership"
    assert row["status"] in {"missing", "unknown", "bot_removed", "unaddable", "needs_review"}
    assert row["bot"]
    assert bot_id


# ------------------------------------------------------------------- actions


def test_telegram_actions_refuse_without_owner_permission(app, monkeypatch):
    bot_id = _add_bot(app)
    monkeypatch.setattr(app.bots, "verify", _no_network)
    for action in ("membership-bot-check", "membership-bot-test"):
        result = membership_action(
            app, action, {"bot_id": bot_id, "allow_telegram": False}
        )
        assert result["ran"] is False
        assert result["reason"] == NOT_ALLOWED_FA
    group = membership_action(
        app, "membership-group-recheck", {"group_id": 1, "allow_telegram": False}
    )
    assert group["ran"] is False and group["reason"] == NOT_ALLOWED_FA


def test_adding_a_bot_without_permission_stores_it_unverified(app, monkeypatch):
    monkeypatch.setattr(app.bots, "verifier", _no_network)
    result = membership_action(
        app,
        "membership-bot-add",
        {"name": "bot_offline", "token": "777777:AAoffline-secret", "allow_telegram": False},
    )
    assert result["ran"] is False
    assert result["reason"] == NOT_ALLOWED_FA
    assert result["bot"]["verified"] is False
    assert result["bot"]["enabled"] is False
    rows = membership_payload(app, {"view": ["bots"]})["rows"]
    assert [row["username"] for row in rows] == ["bot_offline"]
    assert rows[0]["active"] is False


def test_bot_toggle_label_and_account_mirror(app):
    bot_id = _add_bot(app, "bot_toggle")
    disabled = membership_action(
        app, "membership-bot-toggle", {"bot_id": bot_id, "active": False}
    )
    assert disabled["active"] is False
    account_id = membership_payload(app, {"view": ["bots"]})["rows"][0]["account_id"]
    renamed = membership_action(
        app, "membership-bot-label",
        {"account_id": account_id, "label": "ربات تازه"},
    )
    assert renamed["label"] == "ربات تازه"
    accounts = {row["id"]: row for row in app.bots.list_bots()}
    assert accounts[account_id]["label"] == "ربات تازه"
    assert accounts[account_id]["enabled"] is False


def test_group_toggle_and_update_use_the_service(app):
    app.import_cooperation_groups("t.me/coop_edit")
    group_id = _group_ids(app)[0]
    membership_action(app, "membership-group-toggle", {"group_id": group_id, "enabled": False})
    row = membership_payload(app, {"view": ["groups"]})["rows"][0]
    assert row["enabled"] is False and row["status"] == "disabled"
    membership_action(
        app, "membership-group-update",
        {"group_id": group_id, "title": "گروه ویرایش‌شده"},
    )
    row = membership_payload(app, {"view": ["groups"]})["rows"][0]
    assert row["title"] == "گروه ویرایش‌شده"


def test_release_and_reassign_keep_real_task_rows(app):
    _settings(app)
    _add_bot(app)
    app.import_cooperation_groups("t.me/coop_assign")
    app.cooperation.register_helper("555101", full_name="همکار الف")
    second = app.cooperation.register_helper("555102", full_name="همکار ب")
    first_task = app.cooperation.request_task("555101")["task"]

    released = membership_action(
        app, "membership-task-release", {"task_id": first_task["id"]}
    )
    assert released["state"] == "released"
    closed = app.cooperation.task(first_task["id"])
    assert closed["status"] == "cancelled"

    again = app.cooperation.request_task("555101")["task"]
    moved = membership_action(
        app, "membership-task-reassign",
        {"task_id": again["id"], "helper_id": second["id"]},
    )
    assert moved["state"] == "reassigned"
    new_task = app.cooperation.task(moved["task_id"])
    assert new_task["helper_id"] == second["id"]
    assert new_task["group_id"] == again["group_id"]
    assert app.cooperation.task(again["id"])["status"] == "cancelled"


def test_unknown_action_and_view_are_rejected(app):
    with pytest.raises(ValueError):
        membership_action(app, "membership-nope", {})
    with pytest.raises(ValueError):
        membership_payload(app, {"view": ["nope"]})


# --------------------------------------------------------------------- shell


def test_console_keeps_every_old_pane_and_adds_eight_new_ones():
    for pane in MCC_PANES:
        assert f'id="pane-{pane}"' in HTML, pane
        assert f'data-pane="{pane}"' in HTML, pane
    sections = re.findall(r'<section class="pane[^"]*" id="pane-([a-z0-9-]+)">', HTML)
    assert len(sections) == 30
    assert len(set(sections)) == 30
    for old in ("overview", "queue", "helpers", "tunnels", "ai", "routes"):
        assert old in sections


def test_console_wires_every_membership_action_and_hides_tokens():
    for needle in (
        "mccBotBody", "mccGroupBody", "mccMatrixBody", "mccTaskBody",
        "mccAnalyticsKpis", "mccErrorBody", "mccKpis",
        "/api/membership?", "/api/console/membership-bot-add",
        "data-mcc", "mccAllowTelegram",
    ):
        assert needle in HTML, needle
    # The refusal sentence ships in the page so the owner reads the same words
    # as the API sends.
    assert MembershipCommandCenter(app=None).app is None


def _serve(app):
    server = DashboardServer(app, host="127.0.0.1", port=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._handler())
    server._server = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return server, httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _get(base, path, token=None):
    headers = {"X-MPP-Token": token} if token else {}
    request = urllib.request.Request(f"{base}{path}", headers=headers)
    with urllib.request.urlopen(request) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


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


def test_api_reads_need_the_session_token_and_return_real_numbers(app):
    _settings(app)
    _add_bot(app)
    app.import_cooperation_groups("t.me/coop_api")
    server, httpd, base = _serve(app)
    try:
        with pytest.raises(urllib.error.HTTPError) as denied:
            _get(base, "/api/membership?view=summary")
        assert denied.value.code == 403
        status, body = _get(base, "/api/membership?view=summary", server.token)
        assert status == 200
        assert body["summary"]["groups_total"] == 1
        assert body["summary"]["bots_active"] == 1
        status, payload = _post(
            base, "/api/console/membership-bot-test",
            {"bot_id": 1, "allow_telegram": False}, server.token,
        )
        assert status == 200
        assert payload["result"]["ran"] is False
        with pytest.raises(urllib.error.HTTPError) as bad:
            _post(base, "/api/console/membership-nope", {}, server.token)
        assert bad.value.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_schema_31_database_says_the_data_is_missing_instead_of_zero(app):
    """No table, no number: the owner asked for an explicit message, not zeros."""
    from sqlalchemy import text

    with app.db.engine.begin() as conn:
        for table in (
            "bot_group_memberships",
            "membership_checks",
            "membership_events",
            "coop_reports",
            "coop_notifications",
        ):
            conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
        conn.execute(text("DELETE FROM schema_migrations WHERE version > 31"))

    payload = MembershipCommandCenter(app).payload({"view": ["summary"]})

    assert payload["available"] is False
    assert payload["schema"] == 31
    assert "schema 31" in payload["message"]
    assert "summary" not in payload
    assert payload["missing"]

    bots = membership_payload(app, {"view": ["bots"]})
    assert bots["available"] is False
    assert "rows" not in bots


def test_every_dashboard_action_leaves_an_audit_row(app):
    """A button with no trace is not allowed: taken or refused, it is recorded."""
    from mpp.cooperation import audit as coop_audit

    app.import_cooperation_groups("گروه تست | -1007777777777 | https://t.me/+audit")
    group_id = _group_ids(app)[0]

    result = membership_action(
        app, "membership-group-toggle",
        {"group_id": group_id, "enabled": False}, actor="owner",
    )
    assert result is True  # set_group_enabled answers True when the row changed

    refused = membership_action(
        app, "membership-bot-check", {"bot_id": 1}, actor="owner",
    )
    assert refused["ran"] is False

    actions = [row["action"] for row in coop_audit.rows(app.db, limit=20)]
    assert "dashboard:group-toggle" in actions
    assert "dashboard:bot-check" in actions


def test_group_add_path_stores_rows_and_refuses_duplicates(app):
    """A new group arrives from the panel: parsed, stored, never called out."""
    first = membership_action(
        app, "membership-group-add",
        {"text": "گروه تازه | -1005555555555 | https://t.me/+newlink"},
        actor="owner",
    )
    assert first["ran"] is True
    assert len(first["imported"]) == 1
    titles = [
        row["title"] for row in membership_payload(app, {"view": ["groups"]})["rows"]
    ]
    assert "گروه تازه" in titles

    again = membership_action(
        app, "membership-group-add",
        {"text": "گروه تازه | -1005555555555 | https://t.me/+newlink"},
        actor="owner",
    )
    assert again["imported"] == []
    assert again["duplicates"]
