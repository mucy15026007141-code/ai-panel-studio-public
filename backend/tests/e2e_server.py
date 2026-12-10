"""Playwright process entry point. Only the external model and a deliberate transport cut are simulated."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from panel_studio.database import connect
from panel_studio.main import create_app
from panel_studio.model import ModelFailure


class FixtureRoster:
    def __init__(self):
        self.sent_nonpublic_roster = False

    def generate(self, topic, expert_count):
        if topic == "E2E 创建失败":
            raise ModelFailure("MODEL_ERROR", retryable=False)
        roster = {"guests": [
            {"role": "host", "name": "主持人林清", "title": "主持人", "stance": "主持各方审议。"},
            *({"role": "expert", "name": f"专家{position}", "title": f"公共政策研究员 {position}",
               "stance": "关注公平开放。"} for position in range(1, expert_count + 1)),
        ]}
        if topic == "E2E 发布边界" and not self.sent_nonpublic_roster:
            self.sent_nonpublic_roster = True
            roster["guests"][1]["stance"] = "<think>E2E-PRIVATE-ROSTER</think>"
        return roster


class FixtureDiscussion:
    configured = True

    async def complete(self, operation, context):
        topic = context["topic"]
        if operation == "opening":
            await asyncio.sleep(1)
            if topic == "E2E 开场失败":
                raise ModelFailure("MODEL_ERROR", retryable=True, cause="empty_content")
            return {"text": f"现在开始讨论{topic}。请说明各自的建议。"}
        if operation == "intents":
            if topic == "E2E 开场后失败":
                raise ModelFailure("MODEL_ERROR", retryable=False)
            experts = [guest for guest in context["guests"] if guest["role"] == "expert"]
            count = sum(message["kind"] == "expert" for message in context["messages"])
            selected = (count // 2) % len(experts)
            return {"intents": [
                {"guest_id": guest["guest_id"], "action": "raise_hand", "relevance": 3 if i == selected else 1,
                 "public_focus": f"关注{topic}的实施条件。"}
                for i, guest in enumerate(experts)
            ]}
        if operation == "utterance":
            await asyncio.sleep(0.55)
            if (topic == "E2E 发布边界" and not context.get("rewrite_utterance")
                    and not any(message["kind"] == "expert" for message in context["messages"])):
                return {"text": "这条候选发言不符合参与意向。"}
            selected = next(guest for guest in context["guests"] if guest["guest_id"] == context["intent"]["guest_id"])
            view = "我反对一次性开放。" if selected["name"] == "专家2" else "我支持一次性开放。"
            return {"text": f"{topic}应先记录使用需求。{view}"}
        if operation == "check_utterance":
            if topic == "E2E 发布边界" and context["text"] == "这条候选发言不符合参与意向。":
                return {"valid": False, "action": None}
            return {"valid": True, "action": context["intent"]["action"]}
        if operation == "insights":
            await asyncio.sleep(0.55)
            by_expert = {}
            for message in context["messages"]:
                by_expert.setdefault(message["guest_id"], message["seq"])
            if len(by_expert) < 2:
                return {"consensus": [], "disagreements": []}
            sources = list(by_expert.values())[:2]
            return {
                "consensus": [{"text": f"{topic}应先记录使用需求。", "source_seqs": sources}],
                "disagreements": [{"text": f"{topic}是否一次性开放仍有分歧。", "source_seqs": sources}],
            }
        if operation == "check_insights":
            return {"judgments": [
                {"index": candidate["index"], "relation": "conflict" if "分歧" in candidate["text"] else "agreement",
                 "supported": True} for candidate in context["candidates"]
            ]}
        if operation == "bridge":
            return {"text": f"{topic}已有不同意见。下面比较实施成本。"}
        if operation == "summary":
            return {"text": f"{topic}已完成讨论。主持人已整理经过核验的观点。"}
        if operation == "check_summary":
            return {"valid": topic != "E2E 回退总结"}
        raise AssertionError(operation)


class DisconnectFirstStream:
    def __init__(self, app, path):
        self.app = app
        self.path = path
        self.interrupted = set()

    def _is_reconnection_room(self, room_id):
        from contextlib import closing

        with closing(connect(self.path)) as db:
            row = db.execute("SELECT topic FROM discussions WHERE id=?", (room_id,)).fetchone()
        return row is not None and row["topic"] == "E2E 断线重连"

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.endswith("/events"):
            return await self.app(scope, receive, send)
        room_id = path.split("/")[-2]
        if room_id in self.interrupted or not await asyncio.to_thread(self._is_reconnection_room, room_id):
            return await self.app(scope, receive, send)
        disconnected = False

        async def receive_after_cut():
            return {"type": "http.disconnect"} if disconnected else await receive()

        async def send_until_opening(message):
            nonlocal disconnected
            if disconnected:
                return
            if b"\nevent: message.created\n" in message.get("body", b""):
                self.interrupted.add(room_id)
                disconnected = True
                await send({**message, "more_body": False})
            else:
                await send(message)

        await self.app(scope, receive_after_cut, send_until_opening)


if __name__ == "__main__":
    test_dir = Path(".setup")
    test_dir.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="playwright-", dir=test_dir, ignore_cleanup_errors=True) as directory:
        database = Path(directory) / "panel-studio.sqlite3"
        app = create_app(db_path=database, seed=False, model=FixtureRoster(), discussion_model=FixtureDiscussion())
        uvicorn.run(DisconnectFirstStream(app, database), host="127.0.0.1", port=18190, log_level="warning")
