import asyncio
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from conftest import make_draft
from panel_studio import sse
from panel_studio.execution_store import ExecutionStore
from panel_studio.main import create_app
from panel_studio.schemas import Summary


@pytest.fixture
def stream_client(engine_db):
    app = create_app(db_path=engine_db, seed=False, model=object(), discussion_model=object())
    with TestClient(app) as client:
        yield client, app


def path(room, after=None):
    url = f"/api/discussions/{room}/events"
    return url if after is None else f"{url}?after={after}"


def frames(text):
    result = []
    for frame in text.split("\n\n"):
        if frame and not frame.startswith(":"):
            fields = dict(line.split(": ", 1) for line in frame.splitlines())
            result.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return result


def test_errors_and_selected_cursor_validation(stream_client, engine_db):
    client, _ = stream_client
    room = str(make_draft(engine_db).id)
    for url, status, code in [
        (path("bad-id"), 422, "INVALID_INPUT"),
        (path(uuid4()), 404, "DISCUSSION_NOT_FOUND"),
        (path(room), 409, "INVALID_DISCUSSION_STATE"),
    ]:
        response = client.get(url)
        assert (response.status_code, response.json().get("error", {}).get("code")) == (status, code)

    store = ExecutionStore(engine_db)
    store.claim(room, model_ready=True)
    store.fail(room, "MODEL_ERROR")
    for query, last_id in [("-1", ""), ("3", ""), ("", ""), ("1.0", ""), ("1", "bad"), ("1", "9")]:
        response = client.get(path(room, query), headers={"Last-Event-ID": last_id})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_CURSOR"


def test_terminal_replays_in_order_uses_header_and_returns_204_at_end(stream_client, engine_db):
    client, _ = stream_client
    room = str(make_draft(engine_db).id)
    store = ExecutionStore(engine_db)
    store.claim(room, model_ready=True)
    store.record_host(room, "opening", "本场发言。")
    store.summarize(room, "no_candidate")
    store.complete(room, Summary(text="本场总结。", source="model"))
    all_events = client.get(path(room))
    assert all_events.status_code == 200
    assert all_events.headers["content-type"].startswith("text/event-stream")
    expected = [
        (1, "discussion.status"), (2, "message.created"), (3, "discussion.status"),
        (4, "summary.ready"), (5, "discussion.status"),
    ]
    events = frames(all_events.text)
    assert [(seq, kind) for seq, kind, _ in events] == expected
    assert all(set(data) == {"discussion_id", "event_id", "created_at", "payload"} and
               data["discussion_id"] == room and data["event_id"] == seq for seq, _, data in events)
    assert events[-2][2]["payload"] == {"text": "本场总结。", "source": "model"}
    assert events[-1][2]["payload"]["status"] == "completed"
    replay = client.get(path(room, "wrong"), headers={"Last-Event-ID": "3"})
    assert frames(replay.text) == events[3:]
    empty_header = client.get(path(room, 4), headers={"Last-Event-ID": ""})
    assert frames(empty_header.text) == events[4:]
    drained = client.get(path(room, 5))
    assert drained.status_code == 204 and drained.content == b""


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_live_stream_heartbeat_snapshot_race_isolation_and_disconnect(
    stream_client, engine_db, monkeypatch, spec_version,
):
    client, app = stream_client
    a, b = (str(make_draft(engine_db).id) for _ in range(2))
    store = ExecutionStore(engine_db)
    store.claim(a, model_ready=True)
    store.claim(b, model_ready=True)
    initial_a = client.get(f"/api/discussions/{a}").json()["last_event_id"]
    initial_b = client.get(f"/api/discussions/{b}").json()["last_event_id"]
    store.record_host(a, "opening", "甲在订阅前提交。")
    store.record_host(b, "opening", "乙在订阅前提交。")

    async def check():
        async def open_stream(room, after):
            sent = asyncio.Queue()
            received = asyncio.Queue()
            received.put_nowait({"type": "http.request"})
            scope = {
                "type": "http", "asgi": {"version": "3.0", "spec_version": spec_version}, "http_version": "1.1",
                "method": "GET", "scheme": "http", "path": path(room),
                "query_string": f"after={after}".encode(), "headers": [],
                "client": ("127.0.0.1", 10000), "server": ("127.0.0.1", 8000),
            }
            task = asyncio.create_task(app(scope, received.get, sent.put))
            start = await asyncio.wait_for(sent.get(), 2)
            assert start["status"] == 200
            return task, received, sent

        async def next_body(sent):
            return (await asyncio.wait_for(sent.get(), 2))["body"].decode()

        async def next_events(sent):
            async with asyncio.timeout(2):
                while (body := await next_body(sent)).startswith(":"):
                    pass
                return frames(body)

        tasks = []
        try:
            task_a, receive_a, send_a = await open_stream(a, initial_a)
            tasks.append(task_a)
            task_b, _, send_b = await open_stream(b, initial_b)
            tasks.append(task_b)
            history_a = frames(await next_body(send_a))
            history_b = frames(await next_body(send_b))
            assert [(seq, data["payload"]["text"]) for seq, _, data in history_a] == [(2, "甲在订阅前提交。")]
            assert [(seq, data["payload"]["text"]) for seq, _, data in history_b] == [(2, "乙在订阅前提交。")]
            pulse = await next_body(send_a)
            assert pulse.startswith(":") and "id:" not in pulse and pulse.endswith("\n\n")
            await asyncio.to_thread(store.record_host, b, "follow_up", "乙的实时更新。")
            live = await next_events(send_b)
            assert [(seq, data["discussion_id"], data["payload"]["text"]) for seq, _, data in live] == [
                (3, b, "乙的实时更新。"),
            ]
            receive_a.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(task_a, 2)
            await asyncio.to_thread(store.record_host, a, "follow_up", "离开后甲仍可写入。")
            await asyncio.to_thread(store.fail, b, "MODEL_ERROR")
            ending = await next_events(send_b)
            assert [(seq, data["discussion_id"], data["payload"]["status"]) for seq, _, data in ending] == [
                (4, b, "failed"),
            ]
            assert await next_body(send_b) == ""
            await asyncio.wait_for(task_b, 2)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    monkeypatch.setattr(sse, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(sse, "HEARTBEAT_SECONDS", 0.03)
    client.portal.call(check)
    assert client.get(f"/api/discussions/{a}").json()["status"] == "running"
