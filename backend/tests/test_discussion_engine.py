import asyncio
import inspect
import json
import sqlite3
import threading
import time
from collections import Counter
from uuid import uuid4

import pytest
import httpx
from fastapi.testclient import TestClient

from panel_studio.execution_store import ExecutionStore
from panel_studio.discussion_model import DeepSeekDiscussionModel
from panel_studio.main import create_app
from panel_studio.model import ModelFailure
from conftest import make_draft

URL = "/api/discussions"
EMPTY = {"consensus": [], "disagreements": []}


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


class ScriptedModel:
    configured = True

    def __init__(self, hook=None):
        self.hook = hook
        self.calls = []
        self.counts = Counter()

    async def complete(self, operation, context):
        self.calls.append((operation, context))
        key = (context["topic"], operation)
        self.counts[key] += 1
        if self.hook:
            result = self.hook(operation, context, self.counts[key])
            if inspect.isawaitable(result):
                result = await result
            if result is not None:
                return result
        return self.default(operation, context)

    @staticmethod
    def default(operation, context):
        if operation in ("opening", "follow_up", "bridge"):
            return {"text": {
                "opening": "请讨论空间应当如何开放？",
                "follow_up": "怎样处理使用时段冲突？",
                "bridge": "已有开放方案，接下来比较管理成本。",
            }[operation]}
        if operation == "intents":
            experts = [g for g in context["guests"] if g["role"] == "expert"]
            count = sum(m["kind"] == "expert" for m in context["messages"])
            selected = 0 if count < 2 else 1
            return {"intents": [{
                "guest_id": guest["guest_id"], "action": "raise_hand", "relevance": 3 if index == selected else 1,
                "public_focus": "关注公平开放。",
            } for index, guest in enumerate(experts)]}
        if operation == "utterance":
            return {"text": "应对所有年级开放。"}
        if operation == "check_utterance":
            return {"valid": True, "action": context["intent"]["action"]}
        if operation == "check_targets":
            return {"judgments": [{"seq": target["seq"], "has_viewpoint": True} for target in context["targets"]]}
        if operation == "insights":
            authors = {}
            for message in context["messages"]:
                authors[message["guest_id"]] = message["seq"]
            if len(authors) < 2:
                return EMPTY
            return {"consensus": [{"text": "支持向所有年级开放。", "source_seqs": list(authors.values())}],
                    "disagreements": []}
        if operation == "check_insights":
            return {"judgments": [{"index": row["index"], "relation": "agreement", "supported": True}
                                  for row in context["candidates"]]}
        if operation == "summary":
            return {"text": "大家讨论了校园空间的开放安排。"}
        if operation == "check_summary":
            return {"valid": True}
        raise AssertionError(operation)


def client_for(db, model=None, clock=None):
    assert "discussion_model" in inspect.signature(create_app).parameters, "discussion engine and start route are missing"
    return TestClient(create_app(db_path=db, seed=False, discussion_model=model, clock=clock))


def start(client, room):
    return client.post(f"{URL}/{room.id}/start")


def wait_terminal(client, room):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        response = client.get(f"{URL}/{room.id}")
        assert response.status_code == 200
        snapshot = response.json()
        if snapshot["status"] in ("failed", "completed"):
            return snapshot
        time.sleep(0.01)
    pytest.fail("room did not reach a terminal state")


def test_transient_terminal_write_error_recovers_after_preserving_messages(engine_db, monkeypatch):
    room = make_draft(engine_db)
    original_fail = ExecutionStore.fail
    had_transient_error = False

    def fail_once(store, room_id, code):
        nonlocal had_transient_error
        if not had_transient_error:
            had_transient_error = True
            error = sqlite3.OperationalError("simulated busy database")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error
        original_fail(store, room_id, code)

    def hook(operation, context, _call):
        if operation == "intents" and any(message["kind"] == "expert" for message in context["messages"]):
            raise ModelFailure("MODEL_ERROR", retryable=False)

    monkeypatch.setattr(ExecutionStore, "fail", fail_once)
    with client_for(engine_db, ScriptedModel(hook)) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
        assert client.get(URL).json() == {"items": []}
        replay = client.get(f"{URL}/{room.id}/events")
        assert replay.status_code == 200
        assert replay.text.count('"status": "failed"') == 1
        assert client.get(f"{URL}/{room.id}/events?after={snapshot['last_event_id']}").status_code == 204

    assert had_transient_error
    assert snapshot["status"] == "failed" and snapshot["error"]["code"] == "MODEL_ERROR"
    assert [message["kind"] for message in snapshot["messages"]] == ["opening", "expert"]


def test_terminal_write_retries_are_bounded_and_restart_recovers(engine_db, monkeypatch, caplog):
    room = make_draft(engine_db)
    attempts = 0

    def busy(store, room_id, code):
        nonlocal attempts
        attempts += 1
        error = sqlite3.OperationalError("simulated busy database")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise error

    def hook(operation, _context, _call):
        if operation == "opening":
            raise ModelFailure("MODEL_ERROR", retryable=False)

    with monkeypatch.context() as patch:
        patch.setattr(ExecutionStore, "fail", busy)
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            deadline = time.monotonic() + 3
            logged = f"Unable to finalize discussion {room.id}"
            while logged not in caplog.text and time.monotonic() < deadline:
                time.sleep(0.01)
            assert logged in caplog.text
            assert attempts == 3
            assert client.get(f"{URL}/{room.id}").json()["status"] == "running"

    with client_for(engine_db, ScriptedModel()) as client:
        snapshot = client.get(f"{URL}/{room.id}").json()
        assert snapshot["status"] == "failed" and snapshot["error"]["code"] == "DISCUSSION_INTERRUPTED"


def test_insights_are_requested_only_when_distinct_experts_have_spoken(engine_db):
    room = make_draft(engine_db)
    model = ScriptedModel()
    with client_for(engine_db, model) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)

    assert snapshot["status"] == "completed"
    requests = [context["messages"] for operation, context in model.calls if operation == "insights"]
    assert [len(messages) for messages in requests] == [3, 4]
    assert all(len({message["guest_id"] for message in messages}) == 2 for messages in requests)
    assert snapshot["insights"]["consensus"]


@pytest.mark.parametrize(("status", "finish_reason", "content", "reason"), [
    (200, "stop", "   ", "empty_content"),
    (200, "content_filter", "unpublished-provider-text", "content_filter"),
    (200, "stop", '{"wrong_field":"unpublished-provider-text"}', "speech_schema"),
    (200, "stop", '{"text":"第一句。第二句。第三句。"}', "speech_sentence_count"),
    (200, "stop", json.dumps({"text": "第一句。\n第二句。"}), "speech_line_break"),
    (200, "stop", '{"text":"<think>unpublished-provider-text</think>"}', "speech_non_public"),
    (401, "stop", "unpublished-provider-text", "upstream_http"),
])
def test_opening_failure_reports_sanitized_cause_and_never_writes_a_message(
    engine_db, caplog, status, finish_reason, content, reason,
):
    room = make_draft(engine_db)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(status, json={"choices": [{
            "finish_reason": finish_reason,
            "message": {"content": content, "reasoning_content": "private-provider-reasoning"},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    model = DeepSeekDiscussionModel("unpublished-credential", provider)
    try:
        with client_for(engine_db, model) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())
    assert snapshot["status"] == "failed" and snapshot["messages"] == []
    assert snapshot["error"]["code"] == "MODEL_ERROR"
    assert len(requests) == (1 if status == 401 else 2)
    scoped = [record.message for record in caplog.records if record.name == "panel_studio.discussion_engine"]
    assert any(f"room={room.id}" in row and "phase=opening" in row and f"cause={reason}" in row for row in scoped)
    if status == 401:
        assert any("upstream_status=401" in row for row in scoped)
    audit = caplog.text + json.dumps(snapshot, ensure_ascii=False)
    assert all(value not in audit for value in ("unpublished-provider-text", "private-provider-reasoning", "unpublished-credential"))


@pytest.mark.parametrize("rejected", [
    "第一句。第二句。第三句。",
    "第一句。\n第二句。",
    "<think>unpublished-provider-text</think>欢迎各位。",
])
def test_opening_rewrites_invalid_speech_on_the_existing_retry(engine_db, caplog, rejected):
    room = make_draft(engine_db)
    requests = []
    accepted = "请各位从各自角度谈谈这个议题。"

    def respond(request):
        messages = json.loads(request.content)["messages"]
        prompt = messages[0]["content"]
        requests.append(messages)
        answer = accepted if len(requests) == 2 and "重新生成" in prompt and "一句" in prompt else rejected
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": json.dumps({"text": answer})},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    upstream = DeepSeekDiscussionModel("test-credential", provider)

    async def hook(operation, context, _call):
        if operation in ("opening", "opening_repair"):
            return await upstream.complete(operation, context)
        if operation == "intents":
            return pass_batch(context)
        return None

    try:
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())

    assert snapshot["status"] == "completed"
    assert [message["text"] for message in snapshot["messages"] if message["kind"] == "opening"] == [accepted]
    assert len(requests) == 2
    assert requests[0][1] == requests[1][1]
    assert "单行" in requests[0][0]["content"] and "400" in requests[0][0]["content"]
    events = ExecutionStore(engine_db).read_events(str(room.id))
    assert [e["payload"]["text"] for e in events
            if e["type"] == "message.created" and e["payload"]["kind"] == "opening"] == [accepted]
    assert rejected not in caplog.text


def pass_batch(context):
    return {"intents": [{"guest_id": guest["guest_id"], "action": "pass", "public_focus": "暂无新增观点。"}
                        for guest in context["guests"] if guest["role"] == "expert"]}


@pytest.mark.parametrize(("rejected", "phase", "cause"), [
    ("第一句。第二句。第三句。", "utterance", "speech_sentence_count"),
    ("我同意前面的意见。", "check_utterance", "utterance_mismatch"),
])
def test_expert_rewrites_rejected_speech_with_same_intent_and_target(engine_db, caplog, rejected, phase, cause):
    room = make_draft(engine_db)
    requests = []
    accepted = "同时开放会让人手不足，建议先向一个年级试点。"

    def respond(request):
        messages = json.loads(request.content)["messages"]
        requests.append(messages)
        prompt = messages[0]["content"]
        answer = accepted if len(requests) == 2 and "重新生成" in prompt else rejected
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": json.dumps({"text": answer})},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    upstream = DeepSeekDiscussionModel("test-credential", provider)
    checks = []

    async def hook(operation, context, _call):
        if operation == "opening":
            return {"text": "我主张同时向所有年级开放，请各位评议。"}
        if operation == "intents":
            if any(message["kind"] == "expert" for message in context["messages"]):
                return pass_batch(context)
            batch = ScriptedModel.default(operation, context)
            batch["intents"][0].update(action="rebut", target_seq=1, target_has_viewpoint=True)
            return batch
        if operation == "utterance":
            return await upstream.complete(operation, context)
        if operation == "check_utterance":
            checks.append(context["text"])
            return {"valid": context["text"] == accepted, "action": "rebut" if context["text"] == accepted else "add"}
        return None

    try:
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())

    assert snapshot["status"] == "completed"
    assert [message["text"] for message in snapshot["messages"] if message["kind"] == "expert"] == [accepted]
    assert len(requests) == 2 and requests[0][1] == requests[1][1]
    payload = json.loads(requests[1][1]["content"])
    assert payload["intent"]["action"] == "rebut"
    assert payload["target"]["text"] == snapshot["messages"][0]["text"]
    assert checks == ([accepted] if phase == "utterance" else [rejected, accepted])
    assert f"phase={phase} code=MODEL_ERROR cause={cause}" in caplog.text
    assert rejected not in caplog.text
    events = ExecutionStore(engine_db).read_events(str(room.id))
    assert all(rejected not in json.dumps(event, ensure_ascii=False) for event in events)


def test_verifier_checks_the_selected_intent_when_speech_could_fit_two_actions(engine_db):
    room = make_draft(engine_db)
    text = "为了解决同时段拥堵，我建议试行预约并保留现场登记。"
    reviewed = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        prompt = messages[0]["content"]
        context = json.loads(messages[1]["content"])
        reviewed.append(context)
        action = context["intent"]["action"] if "同一句发言也可能满足其他意向" in prompt else "jump_in"
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": json.dumps({"valid": True, "action": action})},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    upstream = DeepSeekDiscussionModel("test-credential", provider)

    async def hook(operation, context, _call):
        if operation == "utterance":
            return {"text": text}
        if operation == "check_utterance":
            return await upstream.complete(operation, context)
        if operation == "intents" and any(message["kind"] == "expert" for message in context["messages"]):
            return pass_batch(context)
        return None

    try:
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())

    assert snapshot["status"] == "completed"
    assert [message["text"] for message in snapshot["messages"] if message["kind"] == "expert"] == [text]
    assert len(reviewed) == 1
    assert reviewed[0]["intent"]["action"] == "raise_hand"
    assert reviewed[0]["text"] == text


@pytest.mark.parametrize(("phase", "cause", "message_count"), [
    ("intents", "nomination_roster", 1),
    ("intents", "speech_line_break", 1),
    ("check_targets", "target_review_coverage", 1),
    ("insights", "insight_schema", 3),
    ("check_insights", "insight_review_coverage", 5),
])
def test_model_round_logs_stage_and_sanitized_validation_cause(engine_db, caplog, phase, cause, message_count):
    room = make_draft(engine_db)
    protected = "not-a-published-model-output"

    def hook(operation, context, _call):
        if operation == "intents":
            batch = ScriptedModel.default(operation, context)
            if phase == "insights" and any(message["kind"] == "expert" for message in context["messages"]):
                batch["intents"][0]["relevance"] = 1
                batch["intents"][1]["relevance"] = 3
            if cause == "nomination_roster":
                batch["intents"].pop()
            if cause == "speech_line_break":
                batch["intents"][0]["public_focus"] = f"{protected}\n另一行"
            if phase == "check_targets":
                batch["intents"][0].update(action="rebut", target_seq=1, target_has_viewpoint=True)
            return batch
        if operation == phase:
            if operation == "check_targets":
                return {"judgments": []}
            if operation == "insights":
                return {"consensus": protected}
            if operation == "check_insights":
                return {"judgments": []}
        return None

    with client_for(engine_db, ScriptedModel(hook)) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)

    assert snapshot["status"] == "failed" and snapshot["error"]["code"] == "MODEL_ERROR"
    assert len(snapshot["messages"]) == message_count
    if phase == "check_insights":
        assert [message["kind"] for message in snapshot["messages"]] == ["opening", "expert", "expert", "follow_up", "expert"]
    assert all(guest["status"] == "idle" for guest in snapshot["guests"])
    assert caplog.text.count(f"room={room.id} phase={phase} code=MODEL_ERROR cause={cause}") == 2
    assert protected not in caplog.text + json.dumps(snapshot, ensure_ascii=False)


@pytest.mark.parametrize("unrecognized", [False, True])
def test_provider_nomination_uses_short_room_ids_with_exact_coverage(engine_db, unrecognized):
    room = make_draft(engine_db)
    requests = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        payload = json.loads(messages[1]["content"])
        previous = any(message["kind"] == "expert" for message in payload["messages"])
        requests.append((messages[0]["content"], payload))
        ids = ["g2", "g1"]
        if unrecognized:
            ids = [str(room.guests[2].id), str(room.guests[1].id)]
        elif not previous and "逐一核对" not in messages[0]["content"]:
            ids = ["g2", "g2"]
        intents = [
            {"guest_id": guest, "action": "pass" if previous else "raise_hand",
             "relevance": None if previous else (3 if index == 0 else 1), "public_focus": "关注公平。"}
            for index, guest in enumerate(ids)
        ]
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": json.dumps({"intents": intents})},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    upstream = DeepSeekDiscussionModel("test-credential", provider)

    async def hook(operation, context, _call):
        if operation == "intents":
            return await upstream.complete(operation, context)
        return None

    try:
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())

    expert_messages = [message for message in snapshot["messages"] if message["kind"] == "expert"]
    if unrecognized:
        assert snapshot["status"] == "failed" and not expert_messages
        assert len(requests) == 2
    else:
        assert snapshot["status"] == "completed"
        assert [message["guest_id"] for message in expert_messages] == [str(room.guests[2].id)]
        assert len(requests) == 4
        assert "逐一核对" in requests[1][0]
        assert requests[1][1] == requests[0][1]
        assert requests[2][1]["messages"][1]["guest_id"] == "g2"
    for _, body in requests:
        assert [guest["guest_id"] for guest in body["guests"]] == ["g0", "g1", "g2"]
        assert body["messages"][0]["guest_id"] == "g0"


def test_six_experts_repair_an_extra_nomination_with_the_existing_retry(engine_db):
    room = make_draft(engine_db, count=6)
    prompts = []

    def respond(request):
        system, user = json.loads(request.content)["messages"]
        prompts.append(system["content"])
        payload = json.loads(user["content"])
        intents = [{"guest_id": guest["guest_id"], "action": "pass", "public_focus": "关注公平。"}
                   for guest in payload["guests"] if guest["role"] == "expert"]
        if len(prompts) == 1:
            intents.append(intents[-1])
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": json.dumps({"intents": intents})},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    upstream = DeepSeekDiscussionModel("test-credential", provider)

    async def hook(operation, context, _call):
        if operation == "intents":
            return await upstream.complete(operation, context)
        return None

    try:
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())

    assert snapshot["status"] == "completed" and snapshot["end_reason"] == "no_candidate"
    assert len(prompts) == 3
    assert "逐一核对" in prompts[1]
    assert "逐一核对" not in prompts[0] + prompts[2]


@pytest.mark.parametrize("phase", ["follow_up", "bridge"])
def test_host_follow_up_and_bridge_repair_speech_format_on_retry(engine_db, phase):
    room = make_draft(engine_db)
    requests = []
    rejected = "先说明选项。\n再讨论成本。"
    repaired = "接下来应该如何比较两种开放方案？"

    def respond(request):
        system, user = json.loads(request.content)["messages"]
        requests.append((system["content"], json.loads(user["content"])))
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps({"text": rejected if len(requests) == 1 else repaired})},
        }]})

    provider = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    upstream = DeepSeekDiscussionModel("test-credential", provider)

    async def hook(operation, context, _call):
        if operation == "intents" and phase == "follow_up":
            return pass_batch(context)
        if operation == phase:
            return await upstream.complete(operation, context)
        return None

    try:
        with client_for(engine_db, ScriptedModel(hook)) as client:
            assert start(client, room).status_code == 202
            snapshot = wait_terminal(client, room)
    finally:
        asyncio.run(provider.aclose())

    assert snapshot["status"] == "completed"
    assert [message["text"] for message in snapshot["messages"] if message["kind"] == "follow_up"] == [repaired]
    assert len(requests) == 2
    assert all("单行" in prompt and "400" in prompt for prompt, _ in requests)
    assert "重新生成" in requests[1][0] and "一句" in requests[1][0]
    assert requests[0][1] == requests[1][1]
    assert rejected not in json.dumps(requests, ensure_ascii=False)


def test_full_flow_starts_once_is_non_round_robin_and_persists_public_events(engine_db):
    room = make_draft(engine_db)
    active, release = threading.Event(), threading.Event()

    async def hook(operation, _context, _call):
        if operation == "opening":
            active.set()
            assert await asyncio.to_thread(release.wait, 3)

    model = ScriptedModel(hook)
    with client_for(engine_db, model) as client:
        first = start(client, room)
        assert first.status_code == 202 and first.json()["status"] == "running"
        assert set(first.json()) == {"id", "topic", "expert_count", "status", "started_at"}
        assert active.wait(2)
        repeat = start(client, room)
        assert repeat.status_code == 200 and repeat.json() == first.json()
        assert client.get(URL).json()["items"] == [first.json()]
        release.set()
        snapshot = wait_terminal(client, room)
        assert start(client, room).status_code == 409
        assert client.get(URL).json() == {"items": []}
        assert client.get(f"{URL}/{room.id}/events?after={snapshot['last_event_id']}").status_code == 204

    assert snapshot["status"] == "completed" and snapshot["end_reason"] == "turn_limit"
    assert snapshot["summary"]["source"] == "model"
    messages = snapshot["messages"]
    assert [m["kind"] for m in messages] == ["opening", "expert", "expert", "follow_up", "expert", "expert"]
    assert messages[1]["guest_id"] == messages[2]["guest_id"] == str(room.guests[1].id)
    assert messages[4]["guest_id"] == messages[5]["guest_id"] == str(room.guests[2].id)
    assert snapshot["insights"]["consensus"][0]["source_seqs"] == [3, 6]
    assert model.counts[(room.topic, "opening")] == model.counts[(room.topic, "bridge")] == 1
    assert next(ctx for op, ctx in model.calls if op == "summary")["verified_insights"] == snapshot["insights"]

    events = ExecutionStore(engine_db).read_events(str(room.id))
    assert [e["event_id"] for e in events] == list(range(1, snapshot["last_event_id"] + 1))
    assert [e["payload"] for e in events if e["type"] == "message.created"] == messages
    assert [e["type"] for e in events[-2:]] == ["summary.ready", "discussion.status"]
    for index, event in enumerate(events):
        if event["type"] == "message.created" and event["payload"]["kind"] == "expert":
            assert events[index - 1]["payload"]["status"] == "speaking"
            assert events[index - 1]["payload"]["guest_id"] == event["payload"]["guest_id"]
    changed = [e["payload"] for e in events if e["type"] == "guest.status"]
    assert {item["status"] for item in changed} == {"idle", "preparing", "speaking"}
    assert all(set(item) == {"guest_id", "status", "public_focus"} for item in changed)
    assert not any(field in json.dumps(events) for field in ('"action"', '"target_seq"', '"reasoning_content"'))


def test_start_validation_and_restart_recovery(engine_db, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    room, stale = make_draft(engine_db), make_draft(engine_db)
    store = ExecutionStore(engine_db)
    store.claim(str(stale.id), model_ready=True)
    store.record_host(str(stale.id), "opening", "保留这条发言。")
    with client_for(engine_db) as client:
        response = start(client, room)
        assert response.status_code == 503 and response.json()["error"]["code"] == "MODEL_NOT_CONFIGURED"
        assert client.get(f"{URL}/{room.id}").json()["last_event_id"] == 0
        wrong_id = client.post(f"{URL}/{uuid4()}/start")
        assert wrong_id.status_code == 404 and wrong_id.json()["error"]["code"] == "DISCUSSION_NOT_FOUND"
        malformed = client.post(f"{URL}/bad-id/start")
        assert malformed.status_code == 422 and malformed.json()["error"]["code"] == "INVALID_INPUT"
        recovered = client.get(f"{URL}/{stale.id}").json()
        assert recovered["status"] == "failed" and recovered["error"]["code"] == "DISCUSSION_INTERRUPTED"
        assert [m["text"] for m in recovered["messages"]] == ["保留这条发言。"]
        response = start(client, stale)
        assert response.status_code == 409 and response.json()["error"]["code"] == "INVALID_DISCUSSION_STATE"


def test_no_candidate_triggers_one_follow_up_and_empty_evidence_fallback(engine_db, caplog):
    room = make_draft(engine_db)

    def hook(operation, context, _call):
        if operation == "intents":
            return pass_batch(context)
        if operation == "check_summary":
            return {"valid": False}

    model = ScriptedModel(hook)
    with client_for(engine_db, model) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
    assert snapshot["status"] == "completed" and snapshot["end_reason"] == "no_candidate"
    assert [m["kind"] for m in snapshot["messages"]] == ["opening", "follow_up"]
    assert model.counts[(room.topic, "intents")] == 2 and model.counts[(room.topic, "utterance")] == 0
    assert snapshot["summary"]["source"] == "fallback"
    assert "尚无" in snapshot["summary"]["text"] and "共识" in snapshot["summary"]["text"]
    assert "分歧" in snapshot["summary"]["text"] and snapshot["insights"] == EMPTY
    assert caplog.text.count(f"room={room.id} phase=check_summary code=MODEL_ERROR cause=summary_not_verified") == 2
    assert f"Summary fallback room={room.id} cause=summary_not_verified" in caplog.text


@pytest.mark.parametrize("recovers", [True, False])
def test_semantic_mismatch_is_retried_and_never_used_as_evidence(engine_db, recovers):
    room = make_draft(engine_db)

    def hook(operation, context, call):
        if operation == "intents":
            batch = ScriptedModel.default(operation, context)
            batch["intents"][0].update(action="rebut", target_seq=1, target_has_viewpoint=True)
            if any(message["kind"] == "expert" for message in context["messages"]):
                return pass_batch(context)
            return batch
        if operation == "opening":
            return {"text": "我主张所有年级同时开放，你们怎么看？"}
        if operation in ("utterance", "check_utterance"):
            assert context["target"]["seq"] == 1 and "所有年级同时开放" in context["target"]["text"]
        if operation == "utterance":
            return {"text": "建议先向一个年级试点。" if recovers and call == 2 else "同意所有年级同时开放。"}
        if operation == "check_utterance" and (call == 1 or not recovers):
            return {"valid": False, "action": "add"}

    model = ScriptedModel(hook)
    with client_for(engine_db, model) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
    experts = [m["text"] for m in snapshot["messages"] if m["kind"] == "expert"]
    assert experts == (["建议先向一个年级试点。"] if recovers else [])
    assert model.counts[(room.topic, "utterance")] == 2
    assert all(g["status"] == "idle" for g in snapshot["guests"])
    assert snapshot["status"] == ("completed" if recovers else "failed")
    if not recovers:
        assert snapshot["error"]["code"] == "MODEL_ERROR"
        assert snapshot["error"]["message"] == "讨论的模型处理失败，已保留已提交的内容。"
        assert ExecutionStore(engine_db).read_events(str(room.id))[-1]["payload"]["error"] == snapshot["error"]
        assert snapshot["summary"] is None and snapshot["end_reason"] is None
        assert not any(op == "insights" for op, _ in model.calls)
    assert "同意所有年级同时开放。" not in json.dumps(ExecutionStore(engine_db).read_events(str(room.id)), ensure_ascii=False)


def test_budget_expires_at_start_and_summary_uses_a_separate_budget(engine_db, caplog):
    room = make_draft(engine_db)
    clock = Clock()

    def hook(operation, _context, _call):
        if operation == "opening":
            clock.now = 180
        if operation == "summary":
            clock.now = 199
        if operation == "check_summary":
            clock.now = 200

    model = ScriptedModel(hook)
    with client_for(engine_db, model, clock) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
    assert snapshot["end_reason"] == "time_limit" and snapshot["messages"] == []
    assert snapshot["summary"]["source"] == "fallback"
    assert [op for op, _ in model.calls] == ["opening", "summary", "check_summary"]
    assert f"Summary fallback room={room.id} cause=summary_deadline" in caplog.text


def test_summary_logs_sanitized_provider_failure_and_fallback(engine_db, caplog):
    room = make_draft(engine_db)

    def hook(operation, context, _call):
        if operation == "intents":
            return pass_batch(context)
        if operation == "summary":
            raise ModelFailure("MODEL_ERROR", retryable=False, cause="upstream_http", upstream_status=402)
        return None

    with client_for(engine_db, ScriptedModel(hook)) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
    assert snapshot["status"] == "completed" and snapshot["summary"]["source"] == "fallback"
    assert f"room={room.id} phase=summary code=MODEL_ERROR cause=upstream_http upstream_status=402" in caplog.text
    assert f"Summary fallback room={room.id} cause=upstream_http" in caplog.text


@pytest.mark.parametrize("mode", ["simultaneous", "final_timeout", "final_invalid"])
def test_turn_limit_checkpoint_and_last_extraction_preserve_verified_insights(engine_db, monkeypatch, mode):
    room = make_draft(engine_db)
    clock = Clock()
    real_record = ExecutionStore.record_expert
    committed = 0

    def record(store, *args):
        nonlocal committed
        message = real_record(store, *args)
        committed += 1
        if committed == 4:
            clock.now = 180 if mode == "simultaneous" else 179
        return message

    monkeypatch.setattr(ExecutionStore, "record_expert", record)

    def hook(operation, context, _call):
        if operation == "insights" and len(context["messages"]) == 4:
            if mode == "final_timeout":
                clock.now = 180
            if mode == "final_invalid":
                return {"bad": "invalid schema"}

    model = ScriptedModel(hook)
    with client_for(engine_db, model, clock) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
    assert committed == 4
    assert snapshot["status"] == "completed"
    assert snapshot["end_reason"] == ("time_limit" if mode == "simultaneous" else "turn_limit")
    assert snapshot["insights"] == {"consensus": [{"text": "支持向所有年级开放。", "source_seqs": [3, 5]}],
                                   "disagreements": []}
    expected = {"simultaneous": 1, "final_timeout": 2, "final_invalid": 3}
    assert model.counts[(room.topic, "insights")] == expected[mode]


def test_parallel_room_runs_through_held_model_call_and_peer_failure(engine_db):
    a, b = make_draft(engine_db, "房间甲隔离标识"), make_draft(engine_db, "房间乙隔离标识")
    blocked, release = threading.Event(), threading.Event()

    async def hook(operation, context, _call):
        if context["topic"] == a.topic and operation == "intents":
            blocked.set()
            assert await asyncio.to_thread(release.wait, 3)
            raise ModelFailure("MODEL_TIMEOUT", retryable=False)

    model = ScriptedModel(hook)
    with client_for(engine_db, model) as client:
        try:
            assert start(client, a).status_code == 202
            assert blocked.wait(2)
            assert start(client, b).status_code == 202
            peer = wait_terminal(client, b)
            assert client.get(f"{URL}/{a.id}").json()["status"] == "running"
        finally:
            release.set()
        failed = wait_terminal(client, a)
    assert failed["error"]["code"] == "MODEL_TIMEOUT" and failed["status"] == "failed"
    assert len(failed["messages"]) == 1 and peer["status"] == "completed"
    for _operation, ctx in model.calls:
        owner = a if ctx["topic"] == a.topic else b
        foreign = b if owner == a else a
        serialized = json.dumps(ctx, ensure_ascii=False)
        assert foreign.topic not in serialized
        assert not any(str(guest.id) in serialized for guest in foreign.guests)
    store = ExecutionStore(engine_db)
    for room, snapshot in ((a, failed), (b, peer)):
        events = store.read_events(str(room.id))
        assert {e["discussion_id"] for e in events} == {str(room.id)}
        assert [e["event_id"] for e in events] == list(range(1, snapshot["last_event_id"] + 1))


def test_schedule_failure_marks_failed_and_returns_sanitized_http_error(engine_db, monkeypatch):
    room = make_draft(engine_db)
    with client_for(engine_db, ScriptedModel()) as client:
        from panel_studio.discussion_engine import DiscussionManager

        def unavailable(*_args):
            raise RuntimeError("test-only scheduler diagnostic")

        monkeypatch.setattr(DiscussionManager, "_schedule", unavailable)
        response = start(client, room)
        assert response.status_code == 500 and response.json()["error"]["code"] == "INTERNAL_ERROR"
        snapshot = client.get(f"{URL}/{room.id}").json()
    assert snapshot["status"] == "failed" and snapshot["error"]["code"] == "INTERNAL_ERROR"
    assert "test-only" not in json.dumps(snapshot)
    assert snapshot["last_event_id"] == 2


def test_lifespan_shutdown_cancels_and_safely_finalizes_running_room(engine_db):
    room = make_draft(engine_db)
    entered, cancelled = threading.Event(), threading.Event()

    async def hook(operation, _context, _call):
        if operation == "intents":
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    with client_for(engine_db, ScriptedModel(hook)) as client:
        assert start(client, room).status_code == 202
        assert entered.wait(2)
    assert cancelled.is_set()
    events = ExecutionStore(engine_db).read_events(str(room.id))
    assert events[-1]["payload"]["status"] == "failed"
    assert events[-1]["payload"]["error"]["code"] == "DISCUSSION_INTERRUPTED"


def test_rejects_question_only_target_before_arbitration_and_selects_other_expert(engine_db):
    room = make_draft(engine_db)

    def hook(operation, context, _call):
        if operation == "intents":
            batch = ScriptedModel.default(operation, context)
            batch["intents"][0].update(action="rebut", target_seq=1, target_has_viewpoint=True)
            if any(message["kind"] == "expert" for message in context["messages"]):
                return pass_batch(context)
            return batch
        if operation == "check_targets":
            assert context["targets"] == [{
                "seq": 1, "guest_id": str(room.guests[0].id), "kind": "opening", "text": "请讨论空间应当如何开放？",
            }]
            return {"judgments": [{"seq": 1, "has_viewpoint": False}]}

    model = ScriptedModel(hook)
    with client_for(engine_db, model) as client:
        assert start(client, room).status_code == 202
        snapshot = wait_terminal(client, room)
    assert snapshot["status"] == "completed"
    experts = [m for m in snapshot["messages"] if m["kind"] == "expert"]
    assert [m["guest_id"] for m in experts] == [str(room.guests[2].id)]
    assert model.counts[(room.topic, "check_targets")] == 1
    focus_events = [e["payload"]["public_focus"] for e in ExecutionStore(engine_db).read_events(str(room.id))
                    if e["type"] == "guest.status" and e["payload"]["guest_id"] == str(room.guests[1].id)]
    assert focus_events == ["关注公平开放。", "暂无新增观点。"]
    assert snapshot["guests"][1]["public_focus"] == focus_events[-1]
