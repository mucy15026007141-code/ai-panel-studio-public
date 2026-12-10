import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from panel_studio.database import connect, initialize_database
from panel_studio.main import create_app
from panel_studio.model import DeepSeekRosterModel, ModelFailure

URL = "/api/discussions"
SNAPSHOT_FIELDS = {
    "id", "topic", "expert_count", "status", "started_at", "created_at", "ended_at",
    "end_reason", "error", "guests", "messages", "insights", "summary", "last_event_id",
}
GUEST_FIELDS = {"id", "role", "position", "name", "title", "stance", "color", "status", "public_focus"}


def candidate_roster(topic, count):
    return {"guests": [
        {"role": "host", "name": "周以宁", "title": "公共议题主持人", "stance": "汇总各方取舍。"},
        *[
            {"role": "expert", "name": f"专家{index}", "title": f"研究方向{index}", "stance": f"{topic}应纳入视角{index}。"}
            for index in range(1, count + 1)
        ],
    ]}


class FakeModel:
    def __init__(self, *outcomes):
        self.outcomes = iter(outcomes)
        self.calls = []

    def generate(self, topic, expert_count):
        self.calls.append((topic, expert_count))
        outcome = next(self.outcomes, candidate_roster)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(topic, expert_count) if callable(outcome) else outcome


@contextmanager
def scenario(tmp_path, model, *, seed=False):
    path = tmp_path / "studio.sqlite3"
    initialize_database(path, seed=seed)
    with TestClient(create_app(db_path=path, model=model, seed=seed)) as client:
        yield client, path


def persisted_counts(path):
    with closing(connect(path)) as connection:
        return tuple(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("discussions", "guests", "discussion_events"))


def assert_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]


def test_creation_trims_topic_uses_default_and_returns_persisted_draft(tmp_path):
    fake = FakeModel()
    with scenario(tmp_path, fake) as (client, path):
        response = client.post(URL, json={"topic": "　城市屋顶能不能做共享花园？\n"})
        assert response.status_code == 201
        draft = response.json()
        assert set(draft) == SNAPSHOT_FIELDS
        assert UUID(draft["id"])
        assert draft["topic"] == "城市屋顶能不能做共享花园？"
        assert datetime.fromisoformat(draft["created_at"]).utcoffset().total_seconds() == 0
        assert draft["status"] == "draft" and draft["expert_count"] == 4
        assert draft["last_event_id"] == 0
        assert all(draft[field] is None for field in ("started_at", "ended_at", "end_reason", "summary", "error"))
        assert draft["messages"] == []
        assert draft["insights"] == {"consensus": [], "disagreements": []}
        guests = draft["guests"]
        assert [guest["role"] for guest in guests] == ["host", "expert", "expert", "expert", "expert"]
        assert [guest["position"] for guest in guests] == [0, 1, 2, 3, 4]
        assert len({guest["id"] for guest in guests}) == len({guest["color"] for guest in guests}) == 5
        for guest in guests:
            assert set(guest) == GUEST_FIELDS and guest["status"] == "idle"
            assert guest["color"].startswith("#") and len(guest["color"]) == 7
        assert guests[0]["public_focus"] is None
        assert all(guest["public_focus"] == guest["stance"] for guest in guests[1:])
        assert client.get(URL + "/" + draft["id"]).json() == draft
        assert client.get(URL).json() == {"items": []}
        assert persisted_counts(path) == (1, 5, 0)
        assert fake.calls == [("城市屋顶能不能做共享花园？", 4)]


@pytest.mark.parametrize(("topic", "count"), [("一", 2), ("🌱" * 200, 6)])
def test_creation_accepts_unicode_and_count_boundaries(tmp_path, topic, count):
    with scenario(tmp_path, FakeModel()) as (client, _):
        response = client.post(URL, json={"topic": topic, "expert_count": count})
    assert response.status_code == 201
    assert response.json()["topic"] == topic
    assert len(response.json()["guests"]) == count + 1


@pytest.mark.parametrize("body", [
    {}, {"topic": " \t　"}, {"topic": 42}, {"topic": "🌱" * 201}, {"topic": "甲\u0000乙"},
    *[{"topic": "有效议题", "expert_count": number} for number in (1, 7, "4", 4.0, True, None)],
    {"topic": "有效议题", "internal": "client-supplied"},
])
def test_invalid_input_does_not_call_model_or_write(tmp_path, body):
    fake = FakeModel()
    with scenario(tmp_path, fake) as (client, path):
        assert_error(client.post(URL, json=body), 422, "INVALID_INPUT")
        assert fake.calls == []
        assert persisted_counts(path) == (0, 0, 0)


@pytest.mark.parametrize(("field", "value"), [
    ("role", "host"), ("role", "observer"), ("name", "　"), ("title", ""), ("stance", 1),
    ("reasoning_content", "private-provider-detail"),
    ("name", "<think>private-provider-detail</think>"),
    ("title", "reasoning_content: private-provider-detail"),
    ("stance", "公开段落。隐藏推理：private-provider-detail"),
])
def test_invalid_model_roles_or_fields_retry_once_and_save_nothing(tmp_path, field, value):
    def invalid(topic, count):
        plan = candidate_roster(topic, count)
        plan["guests"][1][field] = value
        return plan

    fake = FakeModel(invalid, invalid)
    with scenario(tmp_path, fake) as (client, path):
        response = client.post(URL, json={"topic": "职责分配", "expert_count": 2})
        assert_error(response, 502, "MODEL_ERROR")
        assert "private-provider-detail" not in response.text
        assert len(fake.calls) == 2
        assert persisted_counts(path) == (0, 0, 0)


def test_invalid_roster_count_can_recover_and_commit_only_the_valid_attempt(tmp_path):
    fake = FakeModel({"guests": candidate_roster("初次错误", 2)["guests"]}, candidate_roster)
    with scenario(tmp_path, fake) as (client, path):
        assert client.post(URL, json={"topic": "重试议题", "expert_count": 3}).status_code == 201
        assert fake.calls == [("重试议题", 3)] * 2
        assert persisted_counts(path) == (1, 4, 0)


def test_roster_retries_nonpublic_value_and_accepts_ordinary_technical_terms(tmp_path, caplog):
    def invalid(topic, count):
        plan = candidate_roster(topic, count)
        plan["guests"][1]["stance"] = "<think>private-roster-text</think>"
        return plan

    topic = "如何评估模型的思维链和隐藏推理？"
    fake = FakeModel(invalid, candidate_roster)
    with scenario(tmp_path, fake) as (client, path):
        response = client.post(URL, json={"topic": topic, "expert_count": 2})
        assert response.status_code == 201
        draft = response.json()
        snapshot = client.get(URL + "/" + draft["id"])
        assert draft["guests"][1]["public_focus"] == f"{topic}应纳入视角1。"
        assert snapshot.json() == draft
        assert "private-roster-text" not in snapshot.text + caplog.text
        assert fake.calls == [(topic, 2)] * 2
        assert persisted_counts(path) == (1, 3, 0)


@pytest.mark.parametrize(("detail", "upstream_status", "cause", "attempts"), [
    ("upstream", 402, "upstream_http", 1),
    ("transport", None, "transport", 2),
    ("invalid_json", None, "invalid_json", 2),
    ("role", None, "roster_guest_role", 2),
    ("count", None, "roster_role_counts", 2),
])
def test_roster_502_logs_only_sanitized_attempt_details(tmp_path, caplog, detail, upstream_status, cause, attempts):
    topic = "private-topic-marker"
    marker = "private-model-response-marker"
    credential = "test-key-marker"
    calls = []

    def provider(http_request):
        calls.append(http_request)
        if detail == "upstream":
            return httpx.Response(402, text=marker)
        if detail == "transport":
            raise httpx.ConnectError(marker, request=http_request)
        candidate = candidate_roster(marker, 2)
        if detail == "role":
            candidate["guests"][1]["role"] = "observer"
        if detail == "count":
            candidate["guests"][1]["role"] = "host"
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {
                "content": marker if detail == "invalid_json" else json.dumps(candidate),
                "reasoning_content": marker,
            },
        }]})

    with httpx.Client(transport=httpx.MockTransport(provider)) as http:
        with scenario(tmp_path, DeepSeekRosterModel(credential, http)) as (client, path):
            response = client.post(URL, json={"topic": topic, "expert_count": 2})
            assert_error(response, 502, "MODEL_ERROR")
            assert persisted_counts(path) == (0, 0, 0)

    assert len(calls) == attempts
    records = [record.message for record in caplog.records if record.name == "panel_studio.roster"]
    assert len(records) == attempts
    assert len({line.split("request=", 1)[1].split()[0] for line in records}) == 1
    for attempt, line in enumerate(records, start=1):
        assert f"attempt={attempt} code=MODEL_ERROR cause={cause} upstream_status={upstream_status}" in line
        assert f"will_retry={attempt < attempts}" in line
    assert all(value not in caplog.text + response.text for value in (topic, marker, credential))


@pytest.mark.parametrize(("code", "retryable", "status", "calls"), [
    ("MODEL_ERROR", False, 502, 1), ("MODEL_TIMEOUT", True, 504, 2), ("MODEL_NOT_CONFIGURED", False, 503, 1),
])
def test_model_failures_use_public_status_and_no_writes(tmp_path, code, retryable, status, calls):
    fake = FakeModel(*(ModelFailure(code, retryable=retryable) for _ in range(calls)))
    with scenario(tmp_path, fake) as (client, path):
        assert_error(client.post(URL, json={"topic": "议题"}), status, code)
        assert len(fake.calls) == calls
        assert persisted_counts(path) == (0, 0, 0)


def test_missing_server_key_uses_503_and_presets_can_still_be_read(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(db_path=path)) as client:
        assert_error(client.post(URL, json={"topic": "议题"}), 503, "MODEL_NOT_CONFIGURED")
        assert client.get(URL).json() == {"items": []}
        with closing(connect(path)) as connection:
            rows = connection.execute("SELECT id FROM discussions").fetchall()
        assert len(rows) == 5
        assert client.get(URL + "/" + rows[0]["id"]).json()["status"] == "draft"


def test_storage_failure_rolls_back_discussion_and_every_guest(tmp_path):
    with scenario(tmp_path, FakeModel()) as (client, path):
        with closing(connect(path)) as connection:
            connection.execute("""
                CREATE TRIGGER reject_last_guest BEFORE INSERT ON guests WHEN NEW.position = 2
                BEGIN SELECT RAISE(ABORT, 'private-storage-detail'); END
            """)
        response = client.post(URL, json={"topic": "回滚", "expert_count": 2})
        assert_error(response, 500, "INTERNAL_ERROR")
        assert "private-storage-detail" not in response.text
        assert persisted_counts(path) == (0, 0, 0)


def test_model_runs_before_sqlite_write_transaction(tmp_path):
    path = tmp_path / "studio.sqlite3"

    def generate(topic, count):
        with closing(sqlite3.connect(path, timeout=0.1, isolation_level=None)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.commit()
        return candidate_roster(topic, count)

    with scenario(tmp_path, FakeModel(generate)) as (client, _):
        assert client.post(URL, json={"topic": "请求期间数据库仍可写"}).status_code == 201


def test_details_isolate_rosters_messages_insights_and_cursor(tmp_path):
    with scenario(tmp_path, FakeModel()) as (client, path):
        first = client.post(URL, json={"topic": "一场的议题", "expert_count": 2})
        second = client.post(URL, json={"topic": "另一场的议题", "expert_count": 2})
        assert (first.status_code, second.status_code) == (201, 201)
        a, b = first.json(), second.json()
        assert a["id"] != b["id"]
        assert {guest["id"] for guest in a["guests"]}.isdisjoint(guest["id"] for guest in b["guests"])
        when = "2026-11-27T00:00:00Z"
        with closing(connect(path)) as connection:
            for room, text in [(a, "一场的发言"), (b, "另一场的发言")]:
                connection.execute(
                    "UPDATE discussions SET status = 'running', started_at = ?, last_event_id = 1 WHERE id = ?",
                    (when, room["id"]),
                )
                connection.execute(
                    "INSERT INTO messages VALUES (?,1,?,'expert',?,?)",
                    (room["id"], room["guests"][1]["id"], text, when),
                )
                connection.execute(
                    "INSERT INTO discussion_events VALUES (?,1,'message.created','{}',?)", (room["id"], when)
                )
            connection.execute(
                "INSERT INTO messages VALUES (?,2,?,'expert',?,?)",
                (a["id"], a["guests"][2]["id"], "同意一场的发言", when),
            )
            connection.execute(
                """INSERT INTO discussion_insights VALUES
                   (?, '[{"text":"一场共识","source_seqs":[1,2]}]', '[]')""", (a["id"],)
            )
            connection.execute("UPDATE discussions SET last_event_id=2 WHERE id=?", (a["id"],))
            connection.execute("INSERT INTO discussion_events VALUES (?,2,'insights.updated','{}',?)", (a["id"], when))
        details = [client.get(URL + "/" + room["id"]).json() for room in (a, b)]
        assert [[message["text"] for message in room["messages"]] for room in details] == [
            ["一场的发言", "同意一场的发言"], ["另一场的发言"],
        ]
        assert details[0]["insights"]["consensus"] == [{"text": "一场共识", "source_seqs": [1, 2]}]
        assert details[1]["insights"] == {"consensus": [], "disagreements": []}
        assert [room["last_event_id"] for room in details] == [2, 1]
        assert [room["guests"] for room in details] == [a["guests"], b["guests"]]


def test_lists_only_active_rooms_in_contract_order(tmp_path):
    when = "2026-11-27T00:00:00Z"
    later = "2026-11-27T00:01:00Z"
    records = [
        (1, "running", when, None, None, None, None, None),
        (2, "summarizing", when, None, "time_limit", None, None, None),
        (3, "running", later, None, None, None, None, None),
        (4, "completed", later, later, "turn_limit", "结论", "model", None),
        (5, "failed", later, later, None, None, None, "MODEL_TIMEOUT"),
    ]
    with scenario(tmp_path, FakeModel(), seed=True) as (client, path):
        with closing(connect(path)) as connection:
            for index, status, started_at, ended_at, reason, summary, source, error in records:
                connection.execute(
                    """INSERT INTO discussions
                       (id, topic, status, created_at, started_at, ended_at, end_reason, summary_text, summary_source, error_code)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (str(UUID(int=index)), f"议题 {index}", status, when, started_at, ended_at, reason, summary, source, error),
                )
        response = client.get(URL)
        completed = client.get(URL + "/" + str(UUID(int=4)))
        failed = client.get(URL + "/" + str(UUID(int=5)))
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"id": str(UUID(int=index)), "topic": f"议题 {index}", "expert_count": 4, "status": status, "started_at": started_at}
        for index, status, started_at in [(3, "running", later), (2, "summarizing", when), (1, "running", when)]
    ]}
    assert completed.status_code == 200 and completed.json()["summary"] == {"text": "结论", "source": "model"}
    assert failed.status_code == 200 and failed.json()["error"]["code"] == "MODEL_TIMEOUT"


def test_detail_distinguishes_unknown_and_malformed_ids(tmp_path):
    with scenario(tmp_path, FakeModel()) as (client, _):
        assert_error(client.get(URL + "/" + str(uuid4())), 404, "DISCUSSION_NOT_FOUND")
        assert_error(client.get(URL + "/not-a-uuid"), 422, "INVALID_INPUT")
