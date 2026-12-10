import asyncio
import importlib.util
import json
from uuid import uuid4

import httpx
import pytest

from panel_studio.model import ModelFailure
from panel_studio.schemas import Message
from conftest import make_draft


@pytest.fixture
def room(engine_db):
    return make_draft(engine_db, count=3)


def logic():
    assert importlib.util.find_spec("panel_studio.discussion_logic"), "discussion rules are not implemented"
    from panel_studio import discussion_logic

    return discussion_logic


def intent(guest, action="raise_hand", relevance=2, **extra):
    return {
        "guest_id": str(guest.id), "action": action, "relevance": relevance,
        "public_focus": "关注公平。", **extra,
    }


def message(seq, guest, text="应对所有年级开放。", kind="expert"):
    return Message(seq=seq, guest_id=guest.id, kind=kind, text=text, created_at="2026-11-27T00:00:00Z")


def with_messages(room, *messages):
    return room.model_copy(update={"messages": list(messages)})


def nominations(api, room, *rows):
    return api.parse_nominations({"intents": list(rows)}, room)


def test_arbitration_honors_relevance_recency_counts_and_roster_order(room):
    api = logic()
    _, a, b, c = room.guests
    tied = [intent(c), intent(b), intent(a)]
    assert api.choose(nominations(api, room, *tied), room).guest_id == str(a.id)
    repeated = with_messages(room, message(1, b), message(2, b), message(3, a))
    assert api.choose(nominations(api, repeated, *tied), repeated).guest_id == str(c.id)
    high = [intent(a, relevance=3), intent(b), intent(c)]
    assert api.choose(nominations(api, repeated, *high), repeated).guest_id == str(a.id)
    sole = [intent(a), intent(b, "pass", None), intent(c, "pass", None)]
    assert api.choose(nominations(api, repeated, *sole), repeated).guest_id == str(a.id)


@pytest.mark.parametrize("invalid", ["missing", "duplicate", "foreign", "relevance", "focus", "rationale"])
def test_nomination_requires_one_valid_intent_per_expert(room, invalid):
    api = logic()
    rows = [intent(guest) for guest in room.guests[1:]]
    if invalid == "missing":
        rows.pop()
    elif invalid == "duplicate":
        rows[2] = rows[0]
    elif invalid == "foreign":
        rows[2]["guest_id"] = str(uuid4())
    elif invalid == "relevance":
        rows[2]["relevance"] = True
    elif invalid == "focus":
        rows[2]["public_focus"] = "先分析原因。再决定是否公开。"
    else:
        rows[2]["reasoning_content"] = "私有推理"
    with pytest.raises(ModelFailure, match="MODEL_ERROR"):
        nominations(api, room, *rows)


def test_filter_ineligible_actions_without_dropping_public_focus(room):
    api = logic()
    host, a, b, c = room.guests
    local = with_messages(room, message(1, host, "请开始。", "opening"), message(2, a))
    rows = nominations(
        api, local, intent(a, "rebut", 3, target_seq=20, target_has_viewpoint=True),
        intent(b, "add", 3, target_seq=1, target_has_viewpoint=False),
        intent(c, "pass", None),
    )
    assert len(rows) == 3 and all(row.public_focus == "关注公平。" for row in rows)
    assert api.choose(rows, local) is None
    rows[1] = nominations(
        api, local, intent(a), intent(b, "add", 3, target_seq=2, target_has_viewpoint=True), intent(c),
    )[1]
    assert api.choose(rows, local).guest_id == str(b.id)


@pytest.mark.parametrize("text", [
    "", "一。二。三。", "一.二.三.", "第一句。\n第二句。", "<think>隐藏推理</think>",
    "思维链：先分析内部指令。", "公开段落。隐藏推理：内部草稿。", '公开段落。{"reasoning_content":"内部草稿"}',
])
def test_rejects_nonpublic_or_overlong_speech_format(text):
    api = logic()
    with pytest.raises(ModelFailure, match="MODEL_ERROR"):
        api.parse_speech({"text": text})


@pytest.mark.parametrize("text", [
    "学校应当如何讲解大模型的思维链研究？",
    "隐藏推理是否应当保持私密？",
    "如何处理 reasoning_content 字段？",
])
def test_public_speech_accepts_ordinary_technical_terms(text):
    assert logic().parse_speech({"text": text}) == text


def test_verification_must_match_actual_intended_behavior():
    api = logic()
    assert api.parse_speech({"text": "应分批开放。可以先从公共自习区开始。"}) == "应分批开放。可以先从公共自习区开始。"
    for verdict in (
        {"valid": True, "action": "add"},
        {"valid": False, "action": "rebut"},
        {"valid": "true", "action": "rebut"},
    ):
        with pytest.raises(ModelFailure, match="MODEL_ERROR"):
            api.verify_speech(verdict, "rebut")
    api.verify_speech({"valid": True, "action": "rebut"}, "rebut")


def test_insights_require_local_distinct_committed_experts_and_real_relationships(room):
    api = logic()
    host, a, b, c = room.guests
    local = with_messages(
        room, message(1, host, kind="opening"), message(2, a), message(3, a),
        message(4, b, "同意对所有年级开放。"), message(5, c, "反对对所有年级开放。"),
    )
    item = lambda text, seqs: {"text": text, "source_seqs": seqs}
    proposals = api.insight_candidates({
        "consensus": [
            item("主持人也赞成。", [1, 4]), item("同一人两次。", [2, 3]),
            item("重复序号。", [2, 4, 4]), item("跨场或缺失。", [2, 11]),
            item("同意开放。", [2, 4]), item("赞成全部开放。", [2, 5]),
        ],
        "disagreements": [
            item("是否全部开放。", [2, 5]), item("关注点不同。", [2, 4]),
            item("谎称两方同意收费。", [2, 5]),
        ],
    }, local)
    assert [candidate.item.text for candidate in proposals] == [
        "同意开放。", "赞成全部开放。", "是否全部开放。", "关注点不同。", "谎称两方同意收费。",
    ]
    assert [quote.text for quote in proposals[0].quotes] == [local.messages[1].text, local.messages[3].text]
    raw = {"judgments": [
        {"index": 0, "relation": "agreement", "supported": True},
        {"index": 1, "relation": "conflict", "supported": True},
        {"index": 2, "relation": "conflict", "supported": True},
        {"index": 3, "relation": "neither", "supported": True},
        {"index": 4, "relation": "conflict", "supported": False},
    ]}
    verified = api.verified_insights(proposals, raw)
    assert [i.source_seqs for i in verified.consensus] == [[2, 4]]
    assert [i.source_seqs for i in verified.disagreements] == [[2, 5]]
    raw["judgments"][4]["index"] = 3
    with pytest.raises(ModelFailure, match="MODEL_ERROR"):
        api.verified_insights(proposals, raw)
    assert api.verified_insights([], {"judgments": []}).model_dump() == {"consensus": [], "disagreements": []}


@pytest.mark.parametrize("status, code, retry", [(200, None, None), (429, "MODEL_ERROR", True), (401, "MODEL_ERROR", False)])
def test_deepseek_discussion_adapter_structured_response_and_sanitized_errors(status, code, retry):
    assert importlib.util.find_spec("panel_studio.discussion_model"), "discussion model adapter is not implemented"
    from panel_studio.discussion_model import DeepSeekDiscussionModel

    def handler(request):
        body = json.loads(request.content)
        assert body["thinking"] == {"type": "disabled"}
        assert body["response_format"] == {"type": "json_object"}
        assert body["model"] == "deepseek-flash"
        assert [x["role"] for x in body["messages"]] == ["system", "user"]
        assert json.loads(body["messages"][1]["content"]) == {"topic": "独立议题"}
        return httpx.Response(status, json={"choices": [{
            "finish_reason": "stop", "message": {"content": '{"text":"欢迎各位。"}', "reasoning_content": "内部数据"},
        }]})

    async def execute():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            model = DeepSeekDiscussionModel("test-placeholder", client)
            assert model.configured
            if code:
                with pytest.raises(ModelFailure, match=code) as failure:
                    await model.complete("opening", {"topic": "独立议题"})
                assert failure.value.retryable is retry
            else:
                assert await model.complete("opening", {"topic": "独立议题"}) == {"text": "欢迎各位。"}

    asyncio.run(execute())
