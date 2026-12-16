from __future__ import annotations

from tests.conftest import ingest


def test_ingest_is_idempotent(app, source_id):
    first = ingest(app, source_id, suffix="a")
    second = ingest(app, source_id, suffix="a")
    assert first.created is True
    assert second.created is False
    assert first.message_id == second.message_id


def test_shared_media_asset(app, source_id):
    from mpp.core import IncomingMedia
    from mpp.database import MediaAsset, Message

    media = [IncomingMedia(b"image-bytes", "a.png", "image/png")]
    ingest(app, source_id, media=media, suffix="m1")
    ingest(app, source_id, media=media, suffix="m2")

    with app.db.session() as session:
        assert session.query(MediaAsset).count() == 1
        assert session.query(Message).count() == 2


def test_checkpoint_advances(app, source_id):
    from datetime import datetime, timedelta

    from mpp.core import IncomingMessage
    from mpp.database import SourceCheckpoint

    older = datetime(2026, 1, 1, 10, 0, 0)
    newer = older + timedelta(hours=1)
    app.content.ingest(IncomingMessage(source_id, "old-1", older, "old"))
    app.content.ingest(IncomingMessage(source_id, "new-1", newer, "new"))

    with app.db.session() as session:
        checkpoint = session.query(SourceCheckpoint).first()
        assert checkpoint.last_message_id == "new-1"


def test_routing_respects_accepted_sources(app, source_id):
    from mpp.database import Destination, Source

    with app.db.session() as session:
        second = Source(platform="mock", external_id="mock-source-2", title="second")
        session.add(second)
        session.commit()
        second_id = second.id
        destination = session.query(Destination).first()
        destination.accepted_source_ids_json = str([source_id])
        session.commit()

    routes_first = app.routing.routes_for(ingest(app, source_id, suffix="r1").message_id)
    routes_second = app.routing.routes_for(ingest(app, second_id, suffix="r2").message_id)
    assert len(routes_first) == 1
    assert routes_second == []


def test_blocked_destination_titles_are_never_routed(app, source_id):
    """Gold/currency price groups must never receive a forwarded post."""
    from mpp.database import Destination

    with app.db.session() as session:
        destination = session.query(Destination).first()
        destination.title = "گروه قیمت طلا و دلار"
        session.commit()

    routes = app.routing.routes_for(ingest(app, source_id, suffix="blocked1").message_id)
    assert routes == []


def test_a_source_channel_is_never_routed_back_to_itself(app, source_id):
    """A chat that is both source and destination must not forward to itself."""
    from mpp.database import Destination, Source

    with app.db.session() as session:
        source = session.get(Source, source_id)
        destination = session.query(Destination).first()
        destination.platform = source.platform
        destination.external_id = source.external_id
        session.commit()

    routes = app.routing.routes_for(ingest(app, source_id, suffix="self1").message_id)
    assert routes == []


def test_story_flag_does_not_create_a_route(app, source_id):
    """Telegram has no story publishing API: the flag must not emit routes."""
    from mpp.database import Destination

    with app.db.session() as session:
        destination = session.query(Destination).first()
        destination.story_enabled = True
        session.commit()

    routes = app.routing.routes_for(ingest(app, source_id, suffix="s1").message_id)
    assert [route.operation_type for route in routes] == ["channel_post"]
