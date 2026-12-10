import importlib.util
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest

from panel_studio.database import connect
from panel_studio.repository import DiscussionRepository
from panel_studio.schemas import Insights, Summary
from conftest import make_draft


def execution_store(path):
    assert importlib.util.find_spec("panel_studio.execution_store"), "discussion lifecycle/event store is not implemented"
    from panel_studio.execution_store import ExecutionStore

    return ExecutionStore(path)


def test_concurrent_claim_is_atomic_and_returns_one_start(engine_db):
    store = execution_store(engine_db)
    draft = make_draft(engine_db)
    room_id = str(draft.id)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: store.claim(room_id, model_ready=True), range(8)))
    assert sum(created for _, created in results) == 1
    assert {item.status for item, _ in results} == {"running"}
    assert len({item.started_at for item, _ in results}) == 1
    events = store.read_events(room_id, after=0)
    assert [(e["event_id"], e["type"]) for e in events] == [(1, "discussion.status")]
    assert events[0]["payload"] == {
        "status": "running", "started_at": results[0][0].started_at, "ended_at": None,
        "end_reason": None, "error": None,
    }
    assert DiscussionRepository(engine_db).get(room_id).last_event_id == 1


def test_claim_errors_keep_state_and_prioritize_lifecycle(engine_db):
    store = execution_store(engine_db)
    from panel_studio.errors import DiscussionNotFound, InvalidDiscussionState
    from panel_studio.model import ModelFailure

    draft = make_draft(engine_db)
    room_id = str(draft.id)
    with pytest.raises(DiscussionNotFound):
        store.claim(str(uuid4()), model_ready=False)
    with pytest.raises(ModelFailure, match="MODEL_NOT_CONFIGURED"):
        store.claim(room_id, model_ready=False)
    assert store.read_events(room_id) == []
    assert DiscussionRepository(engine_db).get(room_id).status == "draft"
    store.claim(room_id, model_ready=True)
    store.summarize(room_id, "no_candidate")
    item, claimed = store.claim(room_id, model_ready=False)
    assert item.status == "summarizing" and not claimed
    store.complete(room_id, Summary(text="主持人总结。", source="model"))
    with pytest.raises(InvalidDiscussionState):
        store.claim(room_id, model_ready=False)


def test_guest_and_message_events_are_atomic_scoped_and_ordered(engine_db):
    store = execution_store(engine_db)
    first, second = make_draft(engine_db), make_draft(engine_db)
    room_id, peer = str(first.id), str(second.id)
    guest = first.guests[1]
    store.claim(room_id, model_ready=True)
    store.claim(peer, model_ready=True)
    store.record_host(room_id, "opening", "欢迎各位。")
    store.update_focus(room_id, {str(guest.id): "优先考虑公平。"})
    store.update_focus(room_id, {str(guest.id): "优先考虑公平。"})
    store.prepare(room_id, str(guest.id))
    with closing(connect(engine_db)) as connection:
        connection.execute("""CREATE TRIGGER reject_expert BEFORE INSERT ON messages
            WHEN NEW.kind = 'expert' BEGIN SELECT RAISE(ABORT, 'test-only rollback'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.record_expert(room_id, str(guest.id), "公平需要资源支持。")
    snapshot = DiscussionRepository(engine_db).get(room_id)
    assert snapshot.last_event_id == 4
    assert snapshot.guests[1].status == "preparing"
    assert [m.kind for m in snapshot.messages] == ["opening"]
    with closing(connect(engine_db)) as connection:
        connection.execute("DROP TRIGGER reject_expert")
    store.record_expert(room_id, str(guest.id), "公平需要资源支持。")
    store.finish_turn(room_id, str(guest.id), Insights(consensus=[], disagreements=[]))
    tail = store.read_events(room_id, after=4)
    assert [(e["event_id"], e["type"]) for e in tail] == [
        (5, "guest.status"), (6, "message.created"), (7, "guest.status"),
    ]
    assert tail[0]["payload"] == {"guest_id": str(guest.id), "status": "speaking", "public_focus": "优先考虑公平。"}
    assert tail[1]["payload"]["seq"] == 2
    assert tail[2]["payload"]["status"] == "idle"
    assert {event["discussion_id"] for event in tail} == {room_id}
    assert len(store.read_events(peer)) == 1


def test_insight_replacement_and_terminal_events_match_snapshot(engine_db):
    store = execution_store(engine_db)
    draft = make_draft(engine_db)
    room_id = str(draft.id)
    store.claim(room_id, model_ready=True)
    for guest in draft.guests[1:]:
        store.prepare(room_id, str(guest.id))
        store.record_expert(room_id, str(guest.id), "同意优先考虑公平。")
    current = Insights.model_validate({"consensus": [{"text": "支持公平。", "source_seqs": [1, 2]}], "disagreements": []})
    store.finish_turn(room_id, str(draft.guests[2].id), current)
    store.finish_turn(room_id, str(draft.guests[2].id), current)
    store.finish_turn(room_id, str(draft.guests[2].id), Insights(consensus=[], disagreements=[]))
    store.summarize(room_id, "turn_limit")
    store.complete(room_id, Summary(text="主持人总结。", source="fallback"))
    events = store.read_events(room_id)
    assert [e["payload"] for e in events if e["type"] == "insights.updated"] == [
        current.model_dump(), {"consensus": [], "disagreements": []},
    ]
    assert [(e["type"], e["payload"].get("status")) for e in events[-4:]] == [
        ("guest.status", "idle"), ("discussion.status", "summarizing"),
        ("summary.ready", None), ("discussion.status", "completed"),
    ]
    assert events[-2]["payload"] == {"text": "主持人总结。", "source": "fallback"}
    snapshot = DiscussionRepository(engine_db).get(room_id)
    assert snapshot.status == "completed" and snapshot.end_reason == "turn_limit"
    assert snapshot.ended_at and snapshot.last_event_id == len(events)
    assert all(guest.status == "idle" for guest in snapshot.guests)


def test_restart_marks_only_active_rooms_failed_and_keeps_prior_messages(engine_db):
    store = execution_store(engine_db)
    a, b, unopened = (str(make_draft(engine_db).id) for _ in range(3))
    for room_id in (a, b):
        store.claim(room_id, model_ready=True)
        store.record_host(room_id, "opening", "欢迎各位。")
    store.summarize(b, "time_limit")
    store.recover_interrupted()
    store.recover_interrupted()
    repository = DiscussionRepository(engine_db)
    for room_id in (a, b):
        snapshot = repository.get(room_id)
        assert snapshot.status == "failed" and snapshot.error.code == "DISCUSSION_INTERRUPTED"
        assert snapshot.end_reason is None and snapshot.summary is None
        assert [m.text for m in snapshot.messages] == ["欢迎各位。"]
        assert sum(e["payload"].get("status") == "failed" for e in store.read_events(room_id)) == 1
    assert repository.get(unopened).status == "draft"
