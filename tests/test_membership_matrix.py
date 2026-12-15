"""The group x bot matrix: real answers, no click as proof, no dead missions."""

from __future__ import annotations

from datetime import timedelta

import pytest

from mpp.cooperation.models import (
    BotGroupMembership,
    CooperationBot,
    CooperationGroup,
    CooperationGroupBot,
    MembershipCheck,
    MembershipEvent,
)
from mpp.database.clock import utcnow


class ScriptedVerifier:
    """Bot API stand-in: each bot gets an answer the test chooses."""

    def __init__(self, answers: dict[str, dict] | None = None, default: str = "missing"):
        self.answers = answers or {}
        self.default = default
        self.calls: list[tuple[str, str]] = []

    def verify_bot(self, external_id, bot):
        self.calls.append((external_id, bot.get("username") or ""))
        answer = self.answers.get(bot.get("username") or "", {})
        base = {
            "status": self.default,
            "error": "" if self.default == "verified" else "ربات در گروه نیست",
            "error_code": "",
            "retry_after": None,
            "token_invalid": False,
            "admin": False,
        }
        base.update(answer)
        return base


class ChatAwareVerifier(ScriptedVerifier):
    """A scripted verifier that also answers ``getChat``."""

    def __init__(self, chat: dict, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.chat = chat

    def check_chat(self, external_id, bot):
        return dict(self.chat)


def _bot(app, name: str, user_id: str) -> int:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test",
        verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    return next(
        row["id"] for row in app.cooperation.list_bots() if row["username"] == name
    )


def _group_id(app, external_id: str) -> int:
    return next(
        row["id"] for row in app.cooperation.list_groups()
        if row["external_id"] == external_id
    )


@pytest.fixture
def coop(app):
    """No sleeping between calls and no cooldown: the test decides the clock."""
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("scan_budget_per_minute", 6000, actor="test")
    # These fixtures also build link-less groups; phase 5 narrows the domain
    # to invite-link groups unless the switch is off.
    app.cooperation.set_setting("domain_invite_only", False, actor="test")
    app.cooperation.matrix.sleep = lambda _seconds: None
    return app


def _assignable_group(app, title="Coop A", chat="-1001111111111", link="+aaa") -> int:
    app.import_cooperation_groups(f"{title} | {chat} | https://t.me/{link}")
    return _group_id(app, chat)


# --------------------------------------------------------------------- matrix

def test_scan_writes_one_cell_per_bot_plus_history_and_the_legacy_mirror(coop):
    app = coop
    first = _bot(app, "m1", "910001")
    second = _bot(app, "m2", "910002")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier(default="verified")

    result = app.cooperation.scan_group(group_id, source="owner")

    assert result["checked"] == 2
    assert result["verified"] == 2
    assert result["missing"] == 0
    with app.db.session() as session:
        cells = session.query(BotGroupMembership).all()
        checks = session.query(MembershipCheck).all()
        legacy = session.query(CooperationGroupBot).all()
        group = session.get(CooperationGroup, group_id)
    assert {int(cell.bot_id) for cell in cells} == {first, second}
    assert all(cell.status == "verified" for cell in cells)
    assert all(cell.attempt_count == 1 for cell in cells)
    assert len(checks) == 2
    assert {check.source for check in checks} == {"owner"}
    assert all(check.status == "verified" for check in checks)
    # The desktop panel still reads the old table, so it must agree.
    assert len(legacy) == 2
    assert all(row.status == "verified" for row in legacy)
    assert group.status == "completed"


def test_a_missing_bot_keeps_the_group_blocked_but_does_not_complete_it(coop):
    app = coop
    _bot(app, "m3", "910003")
    _bot(app, "m4", "910004")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier({"m4": {"status": "verified"}})

    result = app.cooperation.scan_group(group_id, source="owner")

    assert result["verified"] == 1
    assert result["missing"] == 1
    rows = app.cooperation.matrix_rows()
    row = next(item for item in rows if item["id"] == group_id)
    assert row["blocked"] is True
    assert row["bots_verified"] == 1
    assert {cell["status"] for cell in row["cells"]} == {"missing", "verified"}
    with app.db.session() as session:
        assert session.get(CooperationGroup, group_id).status == "waiting"


def test_a_group_without_a_way_in_gets_no_mission_and_is_listed(coop):
    app = coop
    _bot(app, "m5", "910005")
    app.import_cooperation_groups("-1002222222222")     # numeric id, no invite link
    group_id = _group_id(app, "-1002222222222")

    outcome = app.cooperation.scan_group(group_id, source="owner")

    assert outcome["reason"] == "unaddable"
    assert app.cooperation.request_task("7701")["state"] == "empty"
    needs = app.cooperation.needs_fix()
    assert [row["id"] for row in needs] == [group_id]
    with app.db.session() as session:
        cell = session.query(BotGroupMembership).one()
        group = session.get(CooperationGroup, group_id)
    assert cell.status == "unaddable"
    assert group.status == "needs_review"


def test_verified_membership_is_never_handed_out_again(coop):
    app = coop
    _bot(app, "m6", "910006")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier(default="verified")
    app.cooperation.scan_group(group_id, source="owner")

    assert app.cooperation.stats()["completed"] == 1
    assert app.cooperation.request_task("7702")["state"] == "empty"


def test_a_removed_bot_reopens_the_group_and_records_the_change(coop):
    app = coop
    bot_id = _bot(app, "m7", "910007")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier(default="verified")
    app.cooperation.scan_group(group_id, source="owner")

    app.cooperation.verifier = ScriptedVerifier(default="missing")
    app.cooperation.scan_group(group_id, source="scheduler")

    with app.db.session() as session:
        cell = session.query(BotGroupMembership).one()
        group = session.get(CooperationGroup, group_id)
        events = session.query(MembershipEvent).all()
        checks = session.query(MembershipCheck).count()
    assert cell.status == "bot_removed"
    assert cell.first_seen_missing_at is not None
    assert group.status == "waiting"
    assert [event.kind for event in events] == ["bot_removed"]
    assert int(events[0].bot_id) == bot_id
    assert checks == 2


def test_permission_denied_asks_the_owner_and_never_counts_as_verified(coop):
    app = coop
    _bot(app, "m8", "910008")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier(
        default="verified",
        answers={"m8": {"status": "needs_review", "error": "not enough rights",
                        "error_code": "403"}},
    )

    result = app.cooperation.scan_group(group_id, source="scheduler")

    assert result["verified"] == 0
    assert result["unknown"] == 1
    with app.db.session() as session:
        cell = session.query(BotGroupMembership).one()
        group = session.get(CooperationGroup, group_id)
    assert cell.status == "needs_review"
    assert group.status == "needs_review"


def test_flood_wait_stops_the_cycle_and_sets_the_next_check(coop):
    app = coop
    _bot(app, "m9", "910009")
    first = _assignable_group(app, title="A", chat="-1003333333333", link="+c1")
    _assignable_group(app, title="B", chat="-1004444444444", link="+c2")
    app.cooperation.verifier = ScriptedVerifier(
        default="verified",
        answers={"m9": {"status": "unknown", "retry_after": 120,
                        "error": "Too Many Requests", "error_code": "429"}},
    )

    before = utcnow()
    outcome = app.cooperation.scan_due(limit=5, source="scheduler")

    assert outcome["groups"] == 1                 # the cycle stopped at the first
    assert outcome["stopped"] is True
    with app.db.session() as session:
        group = session.get(CooperationGroup, first)
        events = session.query(MembershipEvent).all()
    assert group.next_check_at is not None
    assert group.next_check_at >= before + timedelta(seconds=100)
    assert [event.kind for event in events] == ["flood_wait"]


def test_an_invalid_token_is_marked_on_the_bot(coop):
    app = coop
    bot_id = _bot(app, "m10", "910010")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier(
        answers={"m10": {"status": "unknown", "token_invalid": True,
                         "error": "Unauthorized", "error_code": "401"}},
    )

    app.cooperation.scan_group(group_id, source="scheduler")

    with app.db.session() as session:
        cell = session.query(BotGroupMembership).one()
        row = session.get(CooperationBot, bot_id)
        events = session.query(MembershipEvent).all()
    assert cell.status == "unknown"
    assert row.token_state == "invalid"
    assert [event.kind for event in events] == ["token_invalid"]


def test_a_deleted_group_is_reported_as_gone_and_not_as_missing_bots(coop):
    app = coop
    _bot(app, "g1", "930001")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ChatAwareVerifier(
        {"status": "gone", "error_code": "400"}
    )

    result = app.cooperation.scan_group(group_id, source="owner")

    assert result["reason"] == "group_gone"
    assert result["checked"] == 0
    with app.db.session() as session:
        group = session.get(CooperationGroup, group_id)
        events = session.query(MembershipEvent).all()
        checks = session.query(MembershipCheck).all()
    assert group.status == "needs_review"
    assert [event.kind for event in events] == ["group_gone"]
    # No cell was guessed from a chat that does not answer.
    assert checks == []


def test_a_network_outage_writes_no_verdict_and_retries_later(coop):
    app = coop
    _bot(app, "g2", "930002")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ChatAwareVerifier(
        {"status": "unknown", "error_code": "network"}
    )

    result = app.cooperation.scan_group(group_id, source="owner")

    assert result["reason"] == "api_unavailable"
    assert result["checked"] == 0
    with app.db.session() as session:
        group = session.get(CooperationGroup, group_id)
        cells = session.query(BotGroupMembership).all()
    assert cells == []
    assert group.next_check_at is not None
    assert group.next_check_at > utcnow() - timedelta(minutes=1)


def test_my_chat_member_marks_a_removed_bot_at_once(coop):
    app = coop
    bot_id = _bot(app, "g3", "930003")
    # The real synced row carries the numeric id Telegram reports in an update.
    with app.db.session() as session:
        session.get(CooperationBot, bot_id).bot_user_id = "930003"
        session.commit()
    group_id = _assignable_group(app, chat="-1001111111111")
    update = {
        "my_chat_member": {
            "chat": {"id": -1001111111111, "username": "coop_a"},
            "new_chat_member": {"user": {"id": 930003}, "status": "member"},
        }
    }

    first = app.cooperation.matrix.apply_chat_member(update)
    assert first["applied"] is True
    assert first["group_id"] == group_id
    assert first["status"] == "verified"

    update["my_chat_member"]["new_chat_member"]["status"] = "kicked"
    second = app.cooperation.matrix.apply_chat_member(update)

    assert second["status"] == "bot_removed"
    with app.db.session() as session:
        cell = session.query(BotGroupMembership).one()
        events = session.query(MembershipEvent).all()
        checks = session.query(MembershipCheck).all()
    assert cell.status == "bot_removed"
    assert [event.kind for event in events] == ["bot_removed"]
    assert len(checks) == 2


def test_my_chat_member_without_a_known_chat_changes_nothing(coop):
    app = coop
    bot_id = _bot(app, "g4", "930004")
    with app.db.session() as session:
        session.get(CooperationBot, bot_id).bot_user_id = "930004"
        session.commit()
    update = {
        "my_chat_member": {
            "chat": {"id": -1009999999999},
            "new_chat_member": {"user": {"id": 930004}, "status": "member"},
        }
    }
    assert app.cooperation.matrix.apply_chat_member(update)["applied"] is False
    with app.db.session() as session:
        assert session.query(BotGroupMembership).all() == []


def test_matrix_counts_are_read_from_the_real_cells(coop):
    app = coop
    _bot(app, "m11", "910011")
    _bot(app, "m12", "910012")
    group_id = _assignable_group(app)
    app.cooperation.verifier = ScriptedVerifier({"m11": {"status": "verified"}})
    app.cooperation.scan_group(group_id, source="owner")

    counts = app.cooperation.membership_counts()

    assert counts["cells"] == {"verified": 1, "missing": 1}
    assert counts["groups_checked"] == 1
    assert isinstance(counts["groups_needing_fix"], int)
