import re
from collections import Counter
from dataclasses import dataclass
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .model import ModelFailure, ModelFailureCause, SpeechTextCause
from .schemas import DiscussionSnapshot, InsightItem, Insights, Message, Text

Action = Literal["raise_hand", "jump_in", "add", "rebut", "pass"]
Relation = Literal["agreement", "conflict", "neither"]
InsightGroup = Literal["consensus", "disagreements"]
PositiveInt = Annotated[int, Field(strict=True, ge=1)]
Relevance = Annotated[int, Field(strict=True, ge=1, le=3)]
NONPUBLIC_MARKUP = re.compile(
    r"""<\s*/?\s*(?:think|reasoning_content)\b|^```|^[{\[]|["']reasoning_content["']\s*[:：]"""
    r"""|(?:^|[。！？!?；;\r\n])\s*(?:[#*>]+\s*)?(?:reasoning_content|隐藏推理|思维链)\**\s*[:：]""",
    re.IGNORECASE,
)
SENTENCE_END = re.compile(r"""[。！？!?]+(?:[”’"'）】」』]+)?|\.(?=\s|[\u3400-\u9fff]|$)""")
TARGETED_ACTIONS = ("add", "rebut")


class ModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Nomination(ModelOutput):
    guest_id: str
    action: Action
    relevance: Relevance | None = None
    public_focus: Annotated[Text, Field(max_length=120)]
    target_seq: PositiveInt | None = None
    target_has_viewpoint: bool = False


class NominationBatch(ModelOutput):
    intents: list[Nomination] = Field(max_length=6)


class TargetJudgment(ModelOutput):
    seq: PositiveInt
    has_viewpoint: bool


class TargetReview(ModelOutput):
    judgments: list[TargetJudgment]


class Speech(ModelOutput):
    text: Annotated[Text, Field(max_length=400)]


class SpeechVerdict(ModelOutput):
    valid: bool
    action: Action | None


class InsightDraft(ModelOutput):
    text: Annotated[Text, Field(max_length=240)]
    source_seqs: list[PositiveInt] = Field(min_length=2, max_length=12)


class InsightBatch(ModelOutput):
    consensus: list[object] = Field(max_length=24)
    disagreements: list[object] = Field(max_length=24)


class InsightVerdict(ModelOutput):
    index: int
    relation: Relation
    supported: bool


class InsightReview(ModelOutput):
    judgments: list[InsightVerdict]


@dataclass(frozen=True)
class InsightCandidate:
    group: InsightGroup
    item: InsightItem
    quotes: list[Message]


Output = TypeVar("Output", bound=ModelOutput)


def invalid_output(cause: ModelFailureCause | None = None) -> ModelFailure:
    return ModelFailure("MODEL_ERROR", retryable=True, cause=cause)


def parse_output(schema: type[Output], raw: object, *, cause: ModelFailureCause | None = None) -> Output:
    try:
        return schema.model_validate(raw)
    except ValidationError:
        raise invalid_output(cause) from None


def public_text(text: str) -> bool:
    return not NONPUBLIC_MARKUP.search(text)


def _short_text_issue(text: str, max_sentences: int) -> SpeechTextCause | None:
    if not public_text(text):
        return "speech_non_public"
    if "\n" in text or "\r" in text:
        return "speech_line_break"
    sentences = [part for part in SENTENCE_END.split(text) if any(c.isalnum() for c in part)]
    if not 1 <= len(sentences) <= max_sentences:
        return "speech_sentence_count"
    return None


def parse_nominations(raw: object, room: DiscussionSnapshot) -> list[Nomination]:
    try:
        batch = NominationBatch.model_validate(raw)
    except ValidationError as error:
        overlong = any(
            issue["loc"] == ("intents",) and issue["type"] == "too_long"
            for issue in error.errors(include_input=False, include_context=False, include_url=False)
        )
        raise invalid_output("nomination_roster" if overlong else "nomination_schema") from None
    expected = {str(guest.id) for guest in room.guests if guest.role == "expert"}
    if len(batch.intents) != len(expected) or {entry.guest_id for entry in batch.intents} != expected:
        raise invalid_output("nomination_roster")
    for entry in batch.intents:
        issue = _short_text_issue(entry.public_focus, 1)
        if issue is not None:
            raise invalid_output(issue)
        if entry.relevance is None and entry.action != "pass":
            raise invalid_output("nomination_relevance")
    return batch.intents


def expert_messages(room: DiscussionSnapshot) -> list[Message]:
    experts = {guest.id for guest in room.guests if guest.role == "expert"}
    return [message for message in room.messages if message.kind == "expert" and message.guest_id in experts]


def nominated_targets(nominations: list[Nomination], room: DiscussionSnapshot) -> list[Message]:
    sequences = {
        entry.target_seq for entry in nominations if entry.action in TARGETED_ACTIONS and entry.target_has_viewpoint
    }
    return [message for message in room.messages if message.seq in sequences]


def review_targets(raw: object, targets: list[Message], nominations: list[Nomination]) -> list[Nomination]:
    review = parse_output(TargetReview, raw, cause="target_review_schema")
    judgments = {judgment.seq: judgment.has_viewpoint for judgment in review.judgments}
    if len(review.judgments) != len(targets) or judgments.keys() != {target.seq for target in targets}:
        raise invalid_output("target_review_coverage")
    return [
        entry.model_copy(update={"target_has_viewpoint": judgments.get(entry.target_seq, False)})
        if entry.action in TARGETED_ACTIONS and entry.target_has_viewpoint else entry
        for entry in nominations
    ]


def choose(nominations: list[Nomination], room: DiscussionSnapshot) -> Nomination | None:
    positions = {str(guest.id): guest.position for guest in room.guests if guest.role == "expert"}
    recent = [str(message.guest_id) for message in expert_messages(room)]
    counts = Counter(recent)
    last_guest = recent[-1] if recent else None
    targets = {message.seq for message in nominated_targets(nominations, room)}
    eligible = (
        entry for entry in nominations
        if entry.action != "pass" and (
            entry.action not in TARGETED_ACTIONS or (entry.target_has_viewpoint and entry.target_seq in targets)
        )
    )
    return min(
        eligible,
        key=lambda entry: (-(entry.relevance or 0), entry.guest_id == last_guest,
                           counts[entry.guest_id], positions[entry.guest_id]),
        default=None,
    )


def parse_speech(raw: object) -> str:
    text = parse_output(Speech, raw, cause="speech_schema").text
    issue = _short_text_issue(text, 2)
    if issue is not None:
        raise invalid_output(issue)
    return text


def verify_speech(raw: object, action: Action) -> None:
    verdict = parse_output(SpeechVerdict, raw, cause="utterance_verdict_schema")
    if not verdict.valid or verdict.action != action:
        raise invalid_output("utterance_mismatch")


def insight_candidates(raw: object, room: DiscussionSnapshot) -> list[InsightCandidate]:
    proposed = parse_output(InsightBatch, raw, cause="insight_schema")
    evidence = {message.seq: message for message in expert_messages(room)}
    groups: tuple[InsightGroup, ...] = ("consensus", "disagreements")
    candidates = []
    for group in groups:
        for raw_item in getattr(proposed, group):
            try:
                item = InsightDraft.model_validate(raw_item)
            except ValidationError:
                continue
            seqs = item.source_seqs
            if len(set(seqs)) != len(seqs) or not set(seqs) <= evidence.keys() or not public_text(item.text):
                continue
            quotes = [evidence[seq] for seq in seqs]
            if len({quote.guest_id for quote in quotes}) >= 2:
                candidates.append(InsightCandidate(group, InsightItem(text=item.text, source_seqs=seqs), quotes))
    return candidates


def verified_insights(candidates: list[InsightCandidate], raw: object) -> Insights:
    review = parse_output(InsightReview, raw, cause="insight_review_schema")
    verdicts = {judgment.index: judgment for judgment in review.judgments}
    if len(review.judgments) != len(candidates) or verdicts.keys() != set(range(len(candidates))):
        raise invalid_output("insight_review_coverage")
    accepted: dict[InsightGroup, list[InsightItem]] = {"consensus": [], "disagreements": []}
    for index, candidate in enumerate(candidates):
        verdict = verdicts[index]
        expected = "agreement" if candidate.group == "consensus" else "conflict"
        if verdict.supported and verdict.relation == expected:
            accepted[candidate.group].append(candidate.item)
    return Insights(**accepted)
