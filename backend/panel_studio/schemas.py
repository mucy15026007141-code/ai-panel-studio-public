from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

Role = Literal["host", "expert"]
DiscussionStatus = Literal["draft", "running", "summarizing", "completed", "failed"]
EndReason = Literal["turn_limit", "time_limit", "no_candidate"]
GuestStatus = Literal["idle", "preparing", "speaking"]


def _strip_text(value: object) -> object:
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("NUL is not supported")
        value.encode("utf-8")
        return value.strip()
    return value


Text = Annotated[str, BeforeValidator(_strip_text), Field(strict=True, min_length=1)]
Topic = Annotated[Text, Field(max_length=200)]
ExpertCount = Annotated[int, Field(strict=True, ge=2, le=6)]


class CreateDiscussion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Topic
    expert_count: ExpertCount = 4


class ProposedGuest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    name: Text
    title: Text
    stance: Text


class ProposedRoster(BaseModel):
    model_config = ConfigDict(extra="forbid")
    guests: list[ProposedGuest] = Field(min_length=3, max_length=7)


class PublicError(BaseModel):
    code: str
    message: str


class ErrorEnvelope(BaseModel):
    error: PublicError


class Guest(BaseModel):
    id: UUID
    role: Role
    position: int
    name: str
    title: str
    stance: str
    color: str
    status: GuestStatus
    public_focus: str | None


class Message(BaseModel):
    seq: int
    guest_id: UUID
    kind: Literal["opening", "expert", "follow_up"]
    text: str
    created_at: str


class InsightItem(BaseModel):
    text: str
    source_seqs: list[int]


class Insights(BaseModel):
    consensus: list[InsightItem]
    disagreements: list[InsightItem]


class Summary(BaseModel):
    text: str
    source: Literal["model", "fallback"]


class DiscussionListItem(BaseModel):
    id: UUID
    topic: str
    expert_count: int
    status: DiscussionStatus
    started_at: str | None


class DiscussionList(BaseModel):
    items: list[DiscussionListItem]


class DiscussionSnapshot(DiscussionListItem):
    created_at: str
    ended_at: str | None
    end_reason: EndReason | None
    error: PublicError | None
    guests: list[Guest]
    messages: list[Message]
    insights: Insights
    summary: Summary | None
    last_event_id: int
