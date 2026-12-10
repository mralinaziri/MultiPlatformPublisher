"""Subscriber onboarding: two dedicated bots + mandatory channel + consent."""

from __future__ import annotations

import json

import pytest

from mpp.customers.gate import blocked_reason
from mpp.customers.onboarding import (
    STATUS_INCOMPLETE,
    STATUS_NEEDS_ATTENTION,
    STATUS_VERIFIED,
    OnboardingError,
    OnboardingService,
)

VERIFIER_TOKEN = "999:verifier-secret"


class FakeTelegram:
    """Bot API double: getMe / getChatMember without a network or a token leak."""

    def __init__(self) -> None:
        self.bots: dict[str, dict] = {}
        self.members: dict[int, dict] = {}
        self.chats: dict[str, dict] = {}
        self.fail: dict[str, Exception] = {}
        self.calls: list[tuple[str, str, dict]] = []

    def add_bot(self, token: str, bot_id: str, username: str = "", **extra) -> None:
        self.bots[token] = {
            "id": int(bot_id),
            "is_bot": True,
            "first_name": username or f"bot{bot_id}",
            "username": username or f"bot{bot_id}",
            "can_join_groups": True,
            "can_read_all_group_messages": False,
            **extra,
        }

    def __call__(self, token: str, method: str, fields: dict) -> dict:
        self.calls.append((token, method, dict(fields)))
        if method in self.fail:
            raise self.fail[method]
        if method == "getChat":
            info = self.chats.get(str(fields.get("chat_id")))
            if info is None:
                return {
                    "ok": False,
                    "description": "Bad Request: chat not found",
                }
            return {"ok": True, "result": info}
        if method == "getMe":
            result = self.bots.get(token)
            if result is None:
                return {"ok": False, "description": "Unauthorized"}
            return {"ok": True, "result": result}
        if method == "getChatMember":
            entry = self.members.get(int(fields["user_id"]))
            if entry is None:
                return {"ok": False, "description": "Bad Request: user not found"}
            return {"ok": True, "result": entry}
        return {"ok": True, "result": True}


def _verifier_account(app, fake: FakeTelegram) -> int:
    fake.add_bot(VERIFIER_TOKEN, "999", "verifier_bot")
    row = app.bots.add(
        "verifier", VERIFIER_TOKEN,
        verification={"ok": True, "username": "verifier_bot", "id": "999"},
    )
    return int(row["id"])


def _customer(app, code: str = "ob-1") -> int:
    row = app.customers.create_customer(
        code, display_name=code, initial_credits=100, actor="test"
    )
    return int(row["id"])


def _service(app, fake: FakeTelegram) -> OnboardingService:
    return OnboardingService(app, call_token=fake)


def _setup(app, fake: FakeTelegram, *, policy_enabled: bool = True,
           code: str = "ob-1") -> tuple[int, int]:
    verifier = _verifier_account(app, fake)
    service = _service(app, fake)
    service.set_policy(
        chat_ref="@official_channel",
        verifier_account_id=verifier,
        enabled=policy_enabled,
        actor="test",
    )
    return _customer(app, code), verifier


def _verify_both_bots(app, fake, service, customer_id) -> None:
    service.record_consent(customer_id, actor="test")
    fake.add_bot("111:slot-one", "111", "first_bot")
    fake.add_bot("222:slot-two", "222", "second_bot")
    service.submit_bot(customer_id, 1, "111:slot-one", actor="test")
    service.submit_bot(customer_id, 2, "222:slot-two", actor="test")


# ------------------------------------------------------------------ happy path


def test_two_distinct_bots_plus_channel_plus_consent_activate_the_subscription(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    fake.members[900001] = {"status": "member", "is_member": True}
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")

    with pytest.raises(OnboardingError) as error:
        service.submit_bot(customer_id, 1, "111:slot-one", actor="test")
    assert "رضایت" in str(error.value)

    service.record_consent(customer_id, actor="test")
    fake.add_bot("111:slot-one", "111", "first_bot", can_read_all_group_messages=True)
    fake.add_bot("222:slot-two", "222", "second_bot")

    first = service.submit_bot(customer_id, 1, "111:slot-one", actor="test")
    assert first["slot1"]["status"] == STATUS_VERIFIED
    assert first["slot1"]["username"] == "first_bot"
    assert first["slot1"]["can_read_all_group_messages"] is True
    assert first["state"] == STATUS_INCOMPLETE  # slot 2 + channel still missing

    service.submit_bot(customer_id, 2, "222:slot-two", actor="test")
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_VERIFIED
    assert row["state"] == STATUS_VERIFIED
    assert row["activated"] is True

    detail = app.customers.get_customer(customer_id)
    assert detail["balance"] == 100  # activation never touches credits
    with app.db.session() as session:
        from mpp.database.models import Customer

        customer = session.get(Customer, customer_id)
        assert customer.onboarding_required is False
        assert customer.onboarding_state == STATUS_VERIFIED
        assert blocked_reason(customer) is None

    # getChatMember was called with the official chat and the subscriber's id.
    calls = [call for call in fake.calls if call[1] == "getChatMember"]
    assert calls[-1][2] == {"chat_id": "@official_channel", "user_id": 900001}


def test_policy_disabled_makes_the_channel_condition_pass_without_a_call(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake, policy_enabled=False)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_VERIFIED
    assert row["state"] == STATUS_VERIFIED
    assert not [call for call in fake.calls if call[1] == "getChatMember"]


# -------------------------------------------------------------- invalid tokens


def test_invalid_token_is_rejected_and_the_slot_stays_unverified(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    with pytest.raises(OnboardingError) as error:
        service.submit_bot(customer_id, 1, "111:unknown-token", actor="test")
    assert "تأیید نشد" in str(error.value)
    row = service.row(customer_id)
    assert row["slot1"]["status"] == STATUS_NEEDS_ATTENTION
    assert row["slot1"]["account_id"] is None
    assert row["state"] == STATUS_NEEDS_ATTENTION


def test_malformed_token_is_rejected_before_any_api_call(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    with pytest.raises(OnboardingError):
        service.submit_bot(customer_id, 1, "not-a-token", actor="test")
    assert not [call for call in fake.calls if call[1] == "getMe"]


def test_the_same_bot_can_not_occupy_both_slots(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    fake.add_bot("111:same", "111", "same_bot")
    service.submit_bot(customer_id, 1, "111:same", actor="test")
    with pytest.raises(OnboardingError) as error:
        service.submit_bot(customer_id, 2, "111:same", actor="test")
    assert "متمایز" in str(error.value)
    assert service.row(customer_id)["slot2"]["status"] == STATUS_NEEDS_ATTENTION


def test_a_bot_already_used_by_another_subscriber_is_refused(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    fake.add_bot("111:shared", "111", "shared_bot")
    service.submit_bot(customer_id, 1, "111:shared", actor="test")

    other_id = _customer(app, "ob-2")
    service.record_consent(other_id, actor="test")
    # Same bot id behind a rotated token must still be refused.
    fake.add_bot("333:rotated", "111", "shared_bot")
    with pytest.raises(OnboardingError) as error:
        service.submit_bot(other_id, 1, "333:rotated", actor="test")
    assert "مشترک" in str(error.value)
    assert service.row(other_id)["slot1"]["status"] == STATUS_NEEDS_ATTENTION


def test_one_token_can_not_be_reused_under_another_bot_id(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    fake.add_bot("111:dup", "111", "dup_bot")
    service.submit_bot(customer_id, 1, "111:dup", actor="test")

    other_id = _customer(app, "ob-3")
    service.record_consent(other_id, actor="test")
    fake.add_bot("111:dup", "777", "other_id_same_token")
    with pytest.raises(OnboardingError):
        service.submit_bot(other_id, 1, "111:dup", actor="test")


def test_consent_is_required_and_recorded_with_actor_and_version(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    with pytest.raises(OnboardingError):
        service.record_consent(customer_id, actor="test", consent=False)
    row = service.record_consent(customer_id, actor="owner-7")
    assert row["consent"]["given"] is True
    assert row["consent"]["actor"] == "owner-7"
    assert row["consent"]["version"] == "1.0"
    assert row["consent"]["at"]


# ------------------------------------------------------------------ the channel


@pytest.mark.parametrize(
    "member, expected_state",
    [
        ({"status": "left", "is_member": False}, STATUS_NEEDS_ATTENTION),
        ({"status": "kicked", "is_member": False}, STATUS_NEEDS_ATTENTION),
        ({"status": "restricted", "is_member": False}, STATUS_NEEDS_ATTENTION),
        ({"status": "restricted", "is_member": True}, STATUS_VERIFIED),
        ({"status": "administrator", "is_member": True}, STATUS_VERIFIED),
        ({"status": "creator", "is_member": True}, STATUS_VERIFIED),
    ],
)
def test_membership_statuses(app, member, expected_state):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.members[900001] = member
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == expected_state
    assert row["state"] == expected_state


def test_network_error_fails_closed_and_explains_why(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.fail["getChatMember"] = TimeoutError("connection reset")
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_NEEDS_ATTENTION
    assert row["state"] != STATUS_VERIFIED
    assert "connection reset" in row["channel"]["error"]


def test_rate_limit_is_reported_not_treated_as_membership(app):
    class RateLimited(Exception):
        code = 429
        retry_after = 30

    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.fail["getChatMember"] = RateLimited("Too Many Requests")
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_NEEDS_ATTENTION
    assert "429" in row["channel"]["error"]


def test_verifier_not_being_an_admin_is_a_clear_error(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.members.clear()  # telegram answers "user not found" for the channel
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_NEEDS_ATTENTION
    assert "عضویت" in row["channel"]["error"] or "not found" in row["channel"]["error"]


def test_missing_telegram_id_blocks_the_channel_step(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_NEEDS_ATTENTION
    assert "شناسه" in row["channel"]["error"]


def test_missing_verifier_token_fails_closed(app):
    fake = FakeTelegram()
    customer_id, verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    app.bots.remove(verifier, actor="test")
    row = service.check_channel(customer_id, actor="test")
    assert row["channel"]["status"] == STATUS_NEEDS_ATTENTION
    assert "بررسی‌کننده" in row["channel"]["error"]


def test_policy_requires_a_real_verifier_bot_and_a_valid_chat_ref(app):
    fake = FakeTelegram()
    _customer_id, verifier = _setup(app, fake)
    service = _service(app, fake)
    with pytest.raises(OnboardingError):
        service.set_policy(chat_ref="@chan", verifier_account_id=999999, enabled=True)
    with pytest.raises(OnboardingError):
        service.set_policy(
            chat_ref="not a channel ref",
            verifier_account_id=verifier,
            enabled=True,
        )
    assert service.policy()["chat_ref"] == "@official_channel"


# ------------------------------------------------------ disconnect & re-check


def test_revoking_a_bot_after_activation_closes_the_gate(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.members[900001] = {"status": "member", "is_member": True}
    assert service.check_channel(customer_id)["state"] == STATUS_VERIFIED

    row = service.revoke_bot(customer_id, 1, actor="test")
    assert row["slot1"]["status"] == STATUS_INCOMPLETE
    assert row["slot1"]["account_id"] is None
    assert row["state"] == STATUS_INCOMPLETE
    with app.db.session() as session:
        from mpp.database.models import Customer

        customer = session.get(Customer, customer_id)
        assert customer.onboarding_required is True
        assert blocked_reason(customer) == "onboarding"


def test_replace_and_reverify_only_touch_the_repaired_step(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)

    fake.add_bot("444:slot-one-new", "444", "replacement_bot")
    row = service.submit_bot(customer_id, 1, "444:slot-one-new", actor="test")
    assert row["slot1"]["username"] == "replacement_bot"
    assert row["slot2"]["status"] == STATUS_VERIFIED  # untouched

    verified = service.reverify_bot(customer_id, 2, actor="test")
    assert verified["slot2"]["status"] == STATUS_VERIFIED

    fake.fail["getMe"] = RuntimeError("telegram unreachable")
    with pytest.raises(OnboardingError):
        service.reverify_bot(customer_id, 2, actor="test")
    after = service.row(customer_id)
    assert after["slot2"]["status"] == STATUS_NEEDS_ATTENTION
    assert after["slot1"]["status"] == STATUS_VERIFIED


def test_leaving_the_channel_is_caught_by_the_periodic_scan(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.members[900001] = {"status": "member", "is_member": True}
    assert service.check_channel(customer_id)["state"] == STATUS_VERIFIED

    fake.members[900001] = {"status": "left", "is_member": False}
    report = service.verify_all(actor="test")
    assert report["checked"] >= 1 and report["changed"] >= 1
    row = service.row(customer_id)
    assert row["state"] == STATUS_NEEDS_ATTENTION
    assert row["channel"]["status"] == STATUS_NEEDS_ATTENTION

    fake.members[900001] = {"status": "member", "is_member": True}
    assert service.check_channel(customer_id)["state"] == STATUS_VERIFIED


def test_verify_due_respects_the_policy_and_the_interval(app):
    fake = FakeTelegram()
    _setup(app, fake, policy_enabled=False)
    service = _service(app, fake)
    assert service.verify_due()["skipped"] is True

    customer_id, _verifier = _setup(app, fake, code="ob-2")
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    fake.members[900001] = {"status": "member", "is_member": True}
    service.check_channel(customer_id)
    assert "checked" in service.verify_due()
    # A second call inside the window does nothing.
    assert service.verify_due()["skipped"] is True


# ------------------------------------------------------------------- secrecy


def test_tokens_never_appear_in_rows_audit_rows_or_errors(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    secret = "111:SUPER-SECRET-TOKEN"
    fake.add_bot(secret, "111", "secret_bot")
    service.submit_bot(customer_id, 1, secret, actor="test")

    serialized = json.dumps(service.row(customer_id), ensure_ascii=False, default=str)
    assert "SUPER-SECRET-TOKEN" not in serialized
    assert "••••••••" not in serialized  # no fake mask either: the token is absent
    assert service.row(customer_id)["slot1"]["has_token"] is True

    with app.db.session() as session:
        from mpp.database.models import AuditLog, Bot

        audit_text = json.dumps(
            [row.detail_json for row in session.query(AuditLog).all()],
            ensure_ascii=False,
        )
        assert "SUPER-SECRET-TOKEN" not in audit_text
        bot = session.query(Bot).filter(Bot.bot_user_id == "111").one()
        assert bot.token_ciphertext  # encrypted at rest
        assert secret.encode() not in bot.token_ciphertext
        assert len(bot.token_sha256) == 64


def test_telegram_identity_is_stored_once_and_rejects_a_duplicate(app):
    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    other = _customer(app, "ob-9")
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    with pytest.raises(OnboardingError) as error:
        service.set_telegram_user_id(other, "900001", actor="test")
    assert "مشتری دیگری" in str(error.value)
    with pytest.raises(OnboardingError):
        service.set_telegram_user_id(customer_id, "abc", actor="test")


# ---------------------------------------------------------------- interfaces


def test_cli_status_and_desktop_page_expose_the_onboarding_surface(app, monkeypatch, capfd):
    import contextlib

    from mpp import cli_console
    from mpp.cli import main

    fake = FakeTelegram()
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.record_consent(customer_id, actor="test")
    secret = "111:CLI-SECRET-TOKEN"
    fake.add_bot(secret, "111", "cli_bot")
    service.submit_bot(customer_id, 1, secret, actor="test")

    @contextlib.contextmanager
    def fake_open(_config):
        yield app

    monkeypatch.setattr(cli_console, "open_app", fake_open)
    assert main(["onboarding", "status", "--json"]) == 0
    # ``main`` reconfigures ``sys.stdout`` at entry, so the CLI output lands on
    # the file descriptor, not in the object ``capsys`` swapped in. Reading the
    # descriptor keeps the check real while the rest of the suite captures.
    output = capfd.readouterr().out
    payload = json.loads(output[output.index("["): output.rindex("]") + 1])
    assert payload[0]["slot1"] == "verified"
    assert "CLI-SECRET-TOKEN" not in output

    from mpp.admin import desktop
    from mpp.dashboard import HTML

    assert ("onboarding", "جذب مشترک") in desktop.NAV_ITEMS
    assert desktop.PAGES["onboarding"].__name__ == "OnboardingPage"
    assert 'id="pane-onboarding"' in HTML
    assert "/api/console/onboarding-check" in HTML
    assert "/api/console/onboarding-destination" in HTML
    assert 'data-act="onb-dest"' in HTML
    assert "onb-dest-result" in HTML
    # The three onboarding customer pickers must carry the real customer id;
    # with a missing key every option would submit an empty (0) customer.
    assert "'onbCustomer','onbConsentCustomer','onbBotCustomer'" in HTML
    assert "fillSelect(id,d.customers,'customer_id','name'" in HTML
    # The form handler resolves values from the submitted form only, so the
    # repeated customer_id fields in three forms never cross over.
    assert "form.elements.namedItem(name)" in HTML


def test_web_console_action_updates_the_channel_policy(app):
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    from mpp.dashboard import DashboardServer

    fake = FakeTelegram()
    _customer_id, verifier = _setup(app, fake)
    server = DashboardServer(app, host="127.0.0.1", port=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._handler())
    server._server = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        body = json.dumps(
            {"chat_ref": "@another_channel", "verifier_account_id": verifier,
             "enabled": True, "actor": "test"}
        ).encode()
        request = urllib.request.Request(
            base + "/api/console/onboarding-policy",
            data=body,
            headers={"Content-Type": "application/json", "X-MPP-Token": server.token},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            payload = json.loads(response.read().decode("utf-8"))
        assert payload["ok"] is True
        assert "chat_ref" not in json.dumps(payload) or "@another_channel" in json.dumps(payload)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert app.onboarding.policy()["chat_ref"] == "@another_channel"


# ---------------------------------------------------------- destination access


def _activated(app, fake):
    customer_id, _verifier = _setup(app, fake)
    service = _service(app, fake)
    service.set_telegram_user_id(customer_id, "900001", actor="test")
    _verify_both_bots(app, fake, service, customer_id)
    return customer_id, service


def test_a_valid_token_does_not_grant_destination_access(app):
    fake = FakeTelegram()
    customer_id, service = _activated(app, fake)
    fake.chats["@dest_group"] = {"id": -100123, "title": "مقصد", "type": "supergroup"}
    fake.members[111] = {"status": "member", "is_member": True,
                         "can_send_messages": True}
    result = service.check_destination(customer_id, 1, "@dest_group", actor="test")
    assert result["chat_title"] == "مقصد"
    assert result["status"] == STATUS_VERIFIED
    assert result["is_member"] is True and result["can_send"] is True
    assert result["error"] == ""

    fake.members[111] = {"status": "left", "is_member": False}
    denied = service.check_destination(customer_id, 1, "@dest_group", actor="test")
    assert denied["status"] == STATUS_NEEDS_ATTENTION
    assert denied["can_send"] is False
    assert "عضو نیست" in denied["error"]

    missing = service.check_destination(customer_id, 1, "@unknown_chat", actor="test")
    assert missing["status"] == STATUS_NEEDS_ATTENTION
    assert "not found" in missing["error"]


def test_web_console_checks_destination_access(app):
    """The onboarding row button must return is_member/can_send/error and audit."""
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    from mpp.dashboard import DashboardServer
    from mpp.database.models import AuditLog

    fake = FakeTelegram()
    customer_id, service = _activated(app, fake)
    # The web console uses the application service; bind it to the Bot API
    # double so the destination check never touches the network.
    app.onboarding = service
    fake.chats["@dest_group"] = {
        "id": -100123, "title": "مقصد تست", "type": "supergroup",
    }
    fake.members[111] = {
        "status": "member", "is_member": True, "can_send_messages": True,
    }
    server = DashboardServer(app, host="127.0.0.1", port=0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._handler())
    server._server = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(chat_ref: str, slot: int = 1) -> dict:
        body = json.dumps(
            {"customer_id": customer_id, "slot": slot, "chat_ref": chat_ref,
             "actor": "test"}
        ).encode()
        request = urllib.request.Request(
            base + "/api/console/onboarding-destination",
            data=body,
            headers={"Content-Type": "application/json", "X-MPP-Token": server.token},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        payload = call("@dest_group")
        assert payload["ok"] is True
        result = payload["result"]
        assert result["chat_title"] == "مقصد تست"
        assert result["is_member"] is True
        assert result["can_send"] is True
        assert result["error"] == ""
        assert result["status"] == STATUS_VERIFIED

        fake.members[111] = {"status": "left", "is_member": False}
        denied = call("@dest_group")["result"]
        assert denied["is_member"] is False
        assert denied["can_send"] is False
        assert "عضو نیست" in denied["error"]

        missing = call("@unknown_chat")["result"]
        assert missing["is_member"] is False
        assert "not found" in missing["error"]
    finally:
        httpd.shutdown()
        httpd.server_close()

    with app.db.session() as session:
        audited = [
            row for row in session.query(AuditLog).all()
            if row.action == "onboarding_bot_destination_checked"
        ]
    assert len(audited) == 3
    assert {row.actor for row in audited} == {"test"}


def test_destination_errors_fail_closed_and_are_audited(app):
    fake = FakeTelegram()
    customer_id, service = _activated(app, fake)
    fake.chats["@dest_group"] = {"id": -100123, "title": "مقصد", "type": "channel"}
    fake.fail["getChat"] = TimeoutError("tunnel down")
    result = service.check_destination(customer_id, 1, "@dest_group", actor="test")
    assert result["status"] == STATUS_NEEDS_ATTENTION
    assert result["can_send"] is False
    assert "tunnel down" in result["error"]
    with app.db.session() as session:
        from mpp.database.models import AuditLog

        actions = [row.action for row in session.query(AuditLog).all()]
    assert "onboarding_bot_destination_checked" in actions

    with pytest.raises(OnboardingError):
        service.check_destination(customer_id, 1, "not a chat", actor="test")
    other = _customer(app, "ob-dest")
    with pytest.raises(OnboardingError):
        service.check_destination(other, 2, "@dest_group", actor="test")


def _activated_with_channel(app, fake):
    customer_id, service = _activated(app, fake)
    fake.members[900001] = {"status": "member", "is_member": True}
    service.check_channel(customer_id, actor="test")
    return customer_id, service


def test_a_failed_replacement_closes_the_gate_again(app):
    """A verified subscriber whose new token fails must stop sending at once."""
    fake = FakeTelegram()
    customer_id, service = _activated_with_channel(app, fake)
    assert service.row(customer_id)["state"] == STATUS_VERIFIED
    with app.db.session() as session:
        from mpp.database.models import Customer

        assert blocked_reason(session.get(Customer, customer_id)) is None

    with pytest.raises(OnboardingError):
        service.submit_bot(customer_id, 1, "111:broken-token", actor="test")

    with app.db.session() as session:
        from mpp.database.models import Customer

        customer = session.get(Customer, customer_id)
        assert customer.onboarding_state == STATUS_NEEDS_ATTENTION
        assert customer.onboarding_required is True
        assert blocked_reason(customer) == "onboarding"


def test_a_new_telegram_id_invalidates_the_checked_channel(app):
    """Membership was proven for the old id; the new one is unchecked."""
    fake = FakeTelegram()
    customer_id, service = _activated_with_channel(app, fake)
    row = service.set_telegram_user_id(customer_id, "900777", actor="test")
    assert row["telegram_user_id"] == "900777"
    assert row["channel"]["status"] == STATUS_INCOMPLETE
    assert row["state"] == STATUS_INCOMPLETE
    with app.db.session() as session:
        from mpp.database.models import Customer

        assert blocked_reason(session.get(Customer, customer_id)) == "onboarding"

    fake.members[900777] = {"status": "member", "is_member": True}
    assert service.check_channel(customer_id)["state"] == STATUS_VERIFIED


def test_destination_can_send_follows_channel_post_rights(app):
    fake = FakeTelegram()
    customer_id, service = _activated_with_channel(app, fake)
    fake.chats["@dest_channel"] = {
        "id": -100900, "title": "کانال مقصد", "type": "channel",
    }
    fake.members[111] = {"status": "administrator", "can_post_messages": False}
    result = service.check_destination(customer_id, 1, "@dest_channel", actor="test")
    assert result["status"] == STATUS_VERIFIED
    assert result["is_member"] is True
    assert result["can_send"] is False
