import asyncio
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Literal, TypeVar

from pydantic import Field

from .discussion_logic import (
    TARGETED_ACTIONS, ModelOutput, Nomination, choose, expert_messages, insight_candidates, invalid_output,
    nominated_targets, parse_nominations, parse_output, parse_speech, public_text, review_targets,
    verified_insights, verify_speech,
)
from .discussion_model import DiscussionModel, Operation
from .errors import DiscussionNotFound
from .execution_store import ExecutionStore, FailureCode
from .model import MODEL_TIMEOUT_SECONDS, ModelFailure
from .repository import DiscussionRepository
from .schemas import DiscussionListItem, DiscussionSnapshot, EndReason, Insights, Message, Summary, Text

RUN_SECONDS = 180
SUMMARY_SECONDS = 20
logger = logging.getLogger(__name__)
SPEECH_TEXT_FAILURES = ("speech_non_public", "speech_line_break", "speech_sentence_count")
SPEECH_FORMAT_FAILURES = (*SPEECH_TEXT_FAILURES, "speech_schema")
TERMINAL_WRITE_ATTEMPTS = 3
RETRYABLE_SQLITE_ERRORS = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR}
Clock = Callable[[], float]
Phase = Literal["opening", "follow_up", "bridge"]
Result = TypeVar("Result")


class DeadlineReached(Exception):
    pass


class ExecutionStartError(Exception):
    pass


@dataclass(frozen=True)
class Budget:
    clock: Clock
    deadline: float

    def remaining(self) -> float:
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise DeadlineReached
        return remaining

    def check(self) -> None:
        self.remaining()


class SummaryOutput(ModelOutput):
    text: Annotated[Text, Field(max_length=800)]


class SummaryVerdict(ModelOutput):
    valid: bool


async def _try_twice(operation: Callable[[], Awaitable[Result]]) -> Result:
    try:
        return await operation()
    except ModelFailure as error:
        if not error.retryable:
            raise
    return await operation()


async def _persist_failure(store: ExecutionStore, room_id: str, code: FailureCode) -> None:
    for attempt in range(TERMINAL_WRITE_ATTEMPTS):
        try:
            await asyncio.to_thread(store.fail, room_id, code)
            return
        except sqlite3.OperationalError as error:
            primary_code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if primary_code not in RETRYABLE_SQLITE_ERRORS or attempt + 1 == TERMINAL_WRITE_ATTEMPTS:
                raise
        await asyncio.sleep(0.1)


def _message_data(message: Message) -> dict:
    return message.model_dump(mode="json", include={"seq", "guest_id", "kind", "text"})


def _context(room: DiscussionSnapshot) -> dict:
    return {
        "topic": room.topic,
        "guests": [
            {"guest_id": str(guest.id), "role": guest.role, "name": guest.name[:120],
             "title": guest.title[:120], "stance": guest.stance[:400]}
            for guest in room.guests
        ],
        "messages": [_message_data(message) for message in room.messages],
        "verified_insights": room.insights.model_dump(),
    }


def _fallback_summary(insights: Insights) -> Summary:
    if not insights.consensus and not insights.disagreements:
        return Summary(text="讨论已结束。目前尚无足够证据确认共识或分歧。", source="fallback")
    sections = ["讨论已结束。"]
    for label, items in (("共识", insights.consensus), ("分歧", insights.disagreements)):
        if items:
            sections.append(f"已核验的{label}包括" + "、".join(item.text.rstrip("。.!！?？") for item in items) + "。")
        else:
            sections.append(f"目前尚无足够证据确认{label}。")
    return Summary(text="".join(sections), source="fallback")


class DiscussionRunner:
    def __init__(self, store: ExecutionStore, repository: DiscussionRepository, model: DiscussionModel, clock: Clock):
        self.store = store
        self.repository = repository
        self.model = model
        self.clock = clock

    async def run(self, room_id: str, started: float) -> None:
        try:
            try:
                reason = await self._discuss(room_id, Budget(self.clock, started + RUN_SECONDS))
            except DeadlineReached:
                reason = "time_limit"
            budget = await asyncio.to_thread(self._start_summary, room_id, reason)
            room = await self._snapshot(room_id)
            summary = await self._summary(room, budget)
            await asyncio.to_thread(self.store.complete, room_id, summary)
        except ModelFailure as error:
            code = "MODEL_TIMEOUT" if error.code == "MODEL_TIMEOUT" else "MODEL_ERROR"
            await _persist_failure(self.store, room_id, code)
        except Exception:
            logger.error("Unable to run discussion %s (%s)", room_id, "INTERNAL_ERROR")
            await _persist_failure(self.store, room_id, "INTERNAL_ERROR")

    def _start_summary(self, room_id: str, reason: EndReason) -> Budget:
        self.store.summarize(room_id, reason)
        return Budget(self.clock, self.clock() + SUMMARY_SECONDS)

    async def _snapshot(self, room_id: str) -> DiscussionSnapshot:
        room = await asyncio.to_thread(self.repository.get, room_id)
        if room is None:
            raise DiscussionNotFound
        return room

    async def _request(self, operation: Operation, context: dict, budget: Budget) -> object:
        try:
            async with asyncio.timeout(min(MODEL_TIMEOUT_SECONDS, budget.remaining())):
                result = await self.model.complete(operation, context)
        except TimeoutError:
            budget.check()
            raise ModelFailure("MODEL_TIMEOUT", retryable=True) from None
        except ModelFailure:
            budget.check()
            raise
        budget.check()
        return result

    async def _validated_request(
        self, room_id: str, operation: Operation, context: dict, budget: Budget,
        validate: Callable[[object], Result],
    ) -> Result:
        try:
            return validate(await self._request(operation, context, budget))
        except ModelFailure as error:
            logger.warning(
                "Discussion request failed room=%s phase=%s code=%s cause=%s upstream_status=%s",
                room_id, operation, error.code, error.cause or "unspecified", error.upstream_status,
            )
            raise

    async def _host(self, phase: Phase, room: DiscussionSnapshot, budget: Budget) -> None:
        context = _context(room)
        operation: Operation = phase
        rewrite = False

        async def generate() -> str:
            nonlocal operation, rewrite
            try:
                payload = {**context, "rewrite_host_speech": True} if rewrite else context
                return parse_speech(await self._request(operation, payload, budget))
            except ModelFailure as error:
                logger.warning(
                    "Host request failed room=%s phase=%s code=%s cause=%s upstream_status=%s",
                    room.id, phase, error.code, error.cause or "unspecified", error.upstream_status,
                )
                if operation == "opening" and error.cause in SPEECH_TEXT_FAILURES:
                    operation = "opening_repair"
                elif phase != "opening" and error.cause in SPEECH_FORMAT_FAILURES:
                    rewrite = True
                raise

        text = await _try_twice(generate)
        kind = "opening" if phase == "opening" else "follow_up"
        await asyncio.to_thread(self.store.record_host, str(room.id), kind, text, budget.check)

    async def _nominate(self, room: DiscussionSnapshot, budget: Budget) -> Nomination | None:
        context = _context(room)
        room_id = str(room.id)
        repair_roster = False

        async def nominate() -> list[Nomination]:
            nonlocal repair_roster
            intent_context = {**context, "repair_nomination_roster": True} if repair_roster else context
            try:
                rows = await self._validated_request(
                    room_id, "intents", intent_context, budget, lambda raw: parse_nominations(raw, room),
                )
            except ModelFailure as error:
                if error.cause == "nomination_roster":
                    repair_roster = True
                raise
            targets = nominated_targets(rows, room)
            if not targets:
                return rows
            payload = {"topic": room.topic, "targets": [_message_data(message) for message in targets]}
            return await self._validated_request(
                room_id, "check_targets", payload, budget, lambda raw: review_targets(raw, targets, rows),
            )

        nominations = await _try_twice(nominate)
        await asyncio.to_thread(
            self.store.update_focus, room_id, {n.guest_id: n.public_focus for n in nominations}, budget.check,
        )
        return choose(nominations, room)

    async def _speak(self, room: DiscussionSnapshot, intent: Nomination, budget: Budget) -> tuple[Message, float]:
        room_id = str(room.id)
        await asyncio.to_thread(self.store.prepare, room_id, intent.guest_id, budget.check)
        context = _context(room)
        target = None
        if intent.action in TARGETED_ACTIONS:
            target = next(_message_data(m) for m in room.messages if m.seq == intent.target_seq)
        context.update({
            "intent": intent.model_dump(include={"guest_id", "action", "public_focus"}),
            "target": target,
        })
        rewrite = False

        async def generate() -> str:
            nonlocal rewrite
            operation: Operation = "utterance"
            try:
                generation_context = {**context, "rewrite_utterance": True} if rewrite else context
                text = parse_speech(await self._request(operation, generation_context, budget))
                operation = "check_utterance"
                verdict = await self._request(operation, {**context, "text": text}, budget)
                verify_speech(verdict, intent.action)
                return text
            except ModelFailure as error:
                logger.warning(
                    "Expert request failed room=%s phase=%s code=%s cause=%s upstream_status=%s",
                    room_id, operation, error.code, error.cause or "unspecified", error.upstream_status,
                )
                if error.cause in (*SPEECH_FORMAT_FAILURES, "utterance_verdict_schema",
                                   "utterance_mismatch"):
                    rewrite = True
                raise

        text = await _try_twice(generate)

        def commit() -> tuple[Message, float]:
            message = self.store.record_expert(room_id, intent.guest_id, text, budget.check)
            return message, self.clock()

        return await asyncio.to_thread(commit)

    async def _extract(self, room: DiscussionSnapshot, budget: Budget) -> Insights:
        messages = expert_messages(room)
        if len({message.guest_id for message in messages}) < 2:
            return Insights(consensus=[], disagreements=[])
        room_id = str(room.id)
        payload = {"topic": room.topic, "messages": [_message_data(message) for message in messages]}

        async def extract() -> Insights:
            candidates = await self._validated_request(
                room_id, "insights", payload, budget, lambda raw: insight_candidates(raw, room),
            )
            if not candidates:
                return Insights(consensus=[], disagreements=[])
            review = {"topic": room.topic, "candidates": [
                {"index": index, "text": candidate.item.text, "quotes": [_message_data(m) for m in candidate.quotes]}
                for index, candidate in enumerate(candidates)
            ]}
            return await self._validated_request(
                room_id, "check_insights", review, budget, lambda raw: verified_insights(candidates, raw),
            )

        return await _try_twice(extract)

    async def _next_speaker(self, room_id: str, budget: Budget) -> tuple[DiscussionSnapshot, Nomination | None]:
        room = await self._snapshot(room_id)
        selected = await self._nominate(room, budget)
        if selected is None:
            await self._host("follow_up", room, budget)
            room = await self._snapshot(room_id)
            selected = await self._nominate(room, budget)
        return room, selected

    async def _discuss(self, room_id: str, budget: Budget) -> EndReason:
        await self._host("opening", await self._snapshot(room_id), budget)
        while True:
            room, selected = await self._next_speaker(room_id, budget)
            if selected is None:
                budget.check()
                return "no_candidate"

            message, committed_at = await self._speak(room, selected, budget)
            if committed_at >= budget.deadline:
                return "time_limit"
            room = room.model_copy(update={"messages": [*room.messages, message]})
            count = len(expert_messages(room))
            at_turn_limit = count >= 2 * room.expert_count
            try:
                insights = await self._extract(room, budget)
                await asyncio.to_thread(self.store.finish_turn, room_id, selected.guest_id, insights, budget.check)
            except (DeadlineReached, ModelFailure):
                if at_turn_limit:
                    return "turn_limit"
                raise
            if at_turn_limit:
                return "turn_limit"
            if count == room.expert_count:
                await self._host("bridge", await self._snapshot(room_id), budget)

    async def _summary(self, room: DiscussionSnapshot, budget: Budget) -> Summary:
        context = _context(room)
        room_id = str(room.id)

        def validate_summary(raw: object) -> str:
            text = parse_output(SummaryOutput, raw, cause="summary_schema").text
            if not public_text(text) or not any(char.isalnum() for char in text):
                raise invalid_output("summary_text")
            return text

        def validate_verdict(raw: object) -> None:
            verdict = parse_output(SummaryVerdict, raw, cause="summary_verdict_schema")
            if not verdict.valid:
                raise invalid_output("summary_not_verified")

        async def generate() -> Summary:
            text = await self._validated_request(room_id, "summary", context, budget, validate_summary)
            await self._validated_request(
                room_id, "check_summary", {**context, "text": text}, budget, validate_verdict,
            )
            budget.check()
            return Summary(text=text, source="model")

        try:
            return await _try_twice(generate)
        except DeadlineReached:
            logger.warning("Summary fallback room=%s cause=summary_deadline", room_id)
        except ModelFailure as failure:
            logger.warning(
                "Summary fallback room=%s cause=%s code=%s upstream_status=%s",
                room_id, failure.cause or failure.code, failure.code, failure.upstream_status,
            )
        return _fallback_summary(room.insights)


class DiscussionManager:
    def __init__(
        self, store: ExecutionStore, repository: DiscussionRepository, model: DiscussionModel,
        clock: Clock = time.monotonic,
    ):
        self.store = store
        self.model = model
        self.clock = clock
        self.runner = DiscussionRunner(store, repository, model, clock)
        self._claims: set[asyncio.Task] = set()
        self._rooms: dict[str, asyncio.Task] = {}

    async def start(self, room_id: str) -> tuple[DiscussionListItem, bool]:
        claim = asyncio.create_task(self._start(room_id))
        self._claims.add(claim)
        claim.add_done_callback(self._claim_done)
        return await asyncio.shield(claim)

    def _claim_done(self, claim: asyncio.Task) -> None:
        self._claims.discard(claim)
        if not claim.cancelled():
            claim.exception()

    async def _start(self, room_id: str) -> tuple[DiscussionListItem, bool]:
        def claim() -> tuple[DiscussionListItem, bool, float]:
            item, created = self.store.claim(room_id, model_ready=self.model.configured)
            return item, created, self.clock()

        item, created, started = await asyncio.to_thread(claim)
        if created:
            try:
                self._schedule(room_id, started)
            except Exception:
                await _persist_failure(self.store, room_id, "INTERNAL_ERROR")
                raise ExecutionStartError from None
        return item, created

    def _schedule(self, room_id: str, started: float) -> None:
        coroutine = self.runner.run(room_id, started)
        try:
            task = asyncio.create_task(coroutine)
        except Exception:
            coroutine.close()
            raise
        self._rooms[room_id] = task
        task.add_done_callback(lambda done: self._room_done(room_id, done))

    def _room_done(self, room_id: str, task: asyncio.Task) -> None:
        self._rooms.pop(room_id)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Unable to finalize discussion %s (%s)", room_id, "INTERNAL_ERROR")

    async def close(self) -> None:
        await asyncio.gather(*self._claims, return_exceptions=True)
        rooms = tuple(self._rooms.items())
        for _, task in rooms:
            task.cancel()
        await asyncio.gather(*(task for _, task in rooms), return_exceptions=True)
        for room_id, _ in rooms:
            await _persist_failure(self.store, room_id, "DISCUSSION_INTERRUPTED")
