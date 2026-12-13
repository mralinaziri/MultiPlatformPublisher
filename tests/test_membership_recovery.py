"""Recovery map: one Bot API answer becomes one clear decision."""

from __future__ import annotations

from mpp.cooperation import recovery
from mpp.cooperation.verifier import BotMembershipVerifier


class ApiError(Exception):
    def __init__(self, code: int, description: str, retry_after: int | None = None):
        super().__init__(description)
        self.code = code
        self.description = description
        if retry_after is not None:
            self.retry_after = retry_after


def test_a_verified_answer_needs_no_action():
    decision = recovery.classify({"status": "verified"})
    assert decision.cell_status == "verified"
    assert decision.reason == "verified"
    assert decision.owner_action is False
    assert decision.stop_cycle is False


def test_a_bot_that_was_inside_and_is_gone_is_reported_as_removed():
    decision = recovery.classify({"status": "missing"}, was_verified=True)
    assert decision.reason == "bot_removed"
    assert decision.cell_status == "bot_removed"


def test_a_bot_that_was_never_added_is_simply_missing():
    decision = recovery.classify({"status": "missing"})
    assert decision.reason == "missing"
    assert decision.cell_status == "missing"


def test_flood_wait_stops_the_cycle_and_carries_the_delay():
    decision = recovery.classify(
        {"status": "unknown", "error_code": "429", "retry_after": 90}
    )
    assert decision.reason == "flood_wait"
    assert decision.stop_cycle is True
    assert decision.retry_after == 90


def test_flood_wait_without_a_delay_still_stops_the_cycle():
    decision = recovery.classify({"status": "unknown", "error": "Too Many Requests"})
    assert decision.reason == "flood_wait"
    assert decision.stop_cycle is True
    assert decision.retry_after and decision.retry_after > 0


def test_a_dead_token_is_an_owner_action():
    decision = recovery.classify({"status": "unknown", "token_invalid": True})
    assert decision.reason == "token_invalid"
    assert decision.owner_action is True
    assert decision.cell_status == "unknown"


def test_no_rights_is_review_not_missing():
    decision = recovery.classify({"status": "needs_review", "error_code": "403"})
    assert decision.reason == "no_rights"
    assert decision.cell_status == "needs_review"


def test_anything_else_is_unknown_and_never_verified():
    decision = recovery.classify({"status": "unknown", "error": "socket closed"})
    assert decision.reason == "unknown"
    assert decision.cell_status == "unknown"
    assert decision.cell_status != "verified"


def test_a_network_outage_is_not_a_verdict_and_stops_the_cycle():
    decision = recovery.classify({"status": "unknown", "error_code": "network"})
    assert decision.reason == "api_unavailable"
    assert decision.cell_status == "unknown"
    assert decision.stop_cycle is True
    assert decision.label_fa


def test_get_chat_tells_a_deleted_group_from_a_missing_bot():
    gone = recovery.classify_chat({"status": "gone", "error_code": "400"})
    assert gone.reason == "group_gone"
    assert gone.owner_action is True

    forbidden = recovery.classify_chat({"status": "forbidden", "error_code": "403"})
    assert forbidden.reason == "no_rights"

    fine = recovery.classify_chat({"status": "ok", "type": "supergroup"})
    assert fine.stop_cycle is False
    assert fine.cell_status == "unknown"


def test_get_chat_maps_a_transport_error_to_api_unavailable():
    class Transport(Exception):
        code = None

    def call(token, method, fields):
        raise Transport("Connection timed out")

    verifier = BotMembershipVerifier(call=call)
    verifier._token = lambda bot: "123:secret"       # noqa: SLF001 - test seam
    answer = verifier.check_chat("-100123", {"id": 1})

    assert answer["status"] == "unknown"
    assert answer["error_code"] == "network"
    assert recovery.classify(answer).reason == "api_unavailable"


def test_a_click_report_is_only_a_claim():
    decision = recovery.classify_report("refuses_bots")
    assert decision.reason == "refuses_bots"
    assert decision.owner_action is True
    assert decision.cell_status != "verified"
    assert recovery.classify_report("bad_link").reason == "broken_link"


# ------------------------------------------------------- real verifier mapping

def test_the_verifier_maps_telegram_errors_without_leaking_a_token():
    def call(token, method, fields):
        raise ApiError(400, "Bad Request: chat not found")

    verifier = BotMembershipVerifier(call=call)
    verifier._token = lambda bot: "123:secret"       # noqa: SLF001 - test seam
    answer = verifier.verify_bot("-100123", {"id": 1, "bot_user_id": "9"})

    assert answer["status"] == "missing"
    assert "123:secret" not in str(answer)


def test_a_401_marks_the_token_and_is_not_a_verdict():
    def call(token, method, fields):
        raise ApiError(401, "Unauthorized")

    verifier = BotMembershipVerifier(call=call)
    verifier._token = lambda bot: "123:secret"       # noqa: SLF001 - test seam
    answer = verifier.verify_bot("@somegroup", {"id": 1, "bot_user_id": "9"})

    assert answer["status"] == "unknown"
    assert answer["token_invalid"] is True
    assert answer["error_code"] == "401"


def test_verify_group_keeps_the_old_vocabulary_for_existing_callers():
    def call(token, method, fields):
        return {"ok": True, "result": {"status": "member"}}

    verifier = BotMembershipVerifier(call=call)
    verifier._token = lambda bot: "123:secret"       # noqa: SLF001 - test seam
    result = verifier.verify_group("@g", [{"id": 7, "bot_user_id": "9"}])

    assert result[7]["status"] == "verified"
