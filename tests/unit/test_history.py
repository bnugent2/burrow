import json

from burrow.core.history import WINDOW, History
from burrow.core.models import Delivery, Source, capture_time


def test_history_is_scoped_searchable_and_deleted_atomically(tmp_path):
    history = History(tmp_path / "capture.sqlite3")
    history.initialize()
    source = Source("Exchange", "events", "topic", "order.#")
    session = history.start("first-broker", source)
    delivery = Delivery(
        capture_time(), "events", "order.created", b'{"event":"order accepted"}', "{}"
    )
    binary = Delivery(capture_time(), "events", "order.paid", b"payment\x00\xff", "{}")
    history.append(session, delivery)
    history.append(session, binary)
    other = history.start("second-broker", source)
    history.append(other, binary)
    empty = history.start("first-broker", Source("Queue", "empty"))

    assert history.latest_source("first-broker").identity == source.identity
    assert history.previous("first-broker", source) == [delivery, binary]
    assert [captured for _, captured in history.page(session, query='"ACCEPTED" order')] == [
        delivery
    ]
    assert history.page(session, query="accepted OR payment") == []
    assert history.page(empty) == []
    assert binary.formatted_body == "00000000  70 61 79 6d 65 6e 74 00 ff"
    assert json.loads(delivery.formatted_body) == {"event": "order accepted"}

    history.delete(session)
    assert history.previous("first-broker", source) == []
    assert history.previous("second-broker", source) == [binary]
    with history.connect() as db:
        assert db.execute(
            "SELECT count(*) FROM message_search WHERE message_search MATCH 'accepted'"
        ).fetchone() == (0,)


def test_keyset_pagination_preserves_capture_order(tmp_path):
    history = History(tmp_path / "capture.sqlite3")
    history.initialize()
    session = history.start("demo", Source("Queue", "orders"))
    for index in range(WINDOW + 3):
        history.append(
            session, Delivery(capture_time(), "", "orders", f"order {index}".encode(), "{}")
        )

    first = history.page(session, query="order")
    assert len(first) == WINDOW + 1
    tail = history.page(session, after=first[WINDOW - 1][0], query="order")
    assert [message.content for _, message in tail] == [
        f"order {index}" for index in range(WINDOW, WINDOW + 3)
    ]


def test_delete_all_cascades_and_preserves_sessions_added_after_confirmation(tmp_path):
    history = History(tmp_path / "capture.sqlite3")
    history.initialize()
    source = Source("Queue", "orders")
    old = [history.start(broker, source) for broker in ("first", "second")]
    new = history.start("later", source)
    for key in (*old, new):
        history.append(key, Delivery(capture_time(), "", "orders", b"order", "{}"))

    assert history.delete_all(through=old[-1]) == 2
    assert [session.key for session in history.sessions()] == [new]
    with history.connect() as db:
        assert db.execute("SELECT count(*) FROM messages").fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM message_search WHERE message_search MATCH 'order'"
        ).fetchone() == (1,)
