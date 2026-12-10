import logging
from uuid import uuid4

from pydantic import ValidationError

from .database import GuestPlan
from .discussion_logic import public_text
from .model import ModelFailure, ModelFailureCause, RosterModel
from .repository import DiscussionRepository
from .schemas import CreateDiscussion, DiscussionSnapshot, ProposedRoster

logger = logging.getLogger(__name__)


def _roster_schema_cause(error: ValidationError) -> ModelFailureCause:
    locations = {tuple(item["loc"]) for item in error.errors(
        include_input=False, include_context=False, include_url=False,
    )}
    guest_fields = [loc for loc in locations if len(loc) >= 2 and loc[0] == "guests" and isinstance(loc[1], int)]
    if any(len(loc) == 3 and loc[2] == "role" for loc in guest_fields):
        return "roster_guest_role"
    if guest_fields:
        return "roster_guest_fields"
    return "roster_schema"


def _validate_candidate(candidate: object, expert_count: int) -> list[GuestPlan]:
    try:
        roster = ProposedRoster.model_validate(candidate)
    except ValidationError as error:
        raise ModelFailure("MODEL_ERROR", retryable=True, cause=_roster_schema_cause(error)) from None

    hosts = [guest for guest in roster.guests if guest.role == "host"]
    experts = [guest for guest in roster.guests if guest.role == "expert"]
    if len(hosts) != 1 or len(experts) != expert_count:
        raise ModelFailure("MODEL_ERROR", retryable=True, cause="roster_role_counts")
    if any(not public_text(value) for guest in roster.guests for value in (guest.name, guest.title, guest.stance)):
        raise ModelFailure("MODEL_ERROR", retryable=True, cause="roster_non_public")
    return [(guest.role, guest.name, guest.title, guest.stance) for guest in hosts + experts]


class RosterService:
    def __init__(self, model: RosterModel, repository: DiscussionRepository):
        self.model = model
        self.repository = repository

    def _request_roster(self, request: CreateDiscussion, request_id: str, attempt: int) -> list[GuestPlan]:
        try:
            candidate = self.model.generate(request.topic, request.expert_count)
            return _validate_candidate(candidate, request.expert_count)
        except ModelFailure as failure:
            logger.warning(
                "Roster request failed request=%s attempt=%d code=%s cause=%s upstream_status=%s will_retry=%s",
                request_id, attempt, failure.code, failure.cause or "unspecified",
                failure.upstream_status, attempt == 1 and failure.retryable,
            )
            raise

    def create(self, request: CreateDiscussion) -> DiscussionSnapshot:
        request_id = uuid4().hex
        try:
            guests = self._request_roster(request, request_id, 1)
        except ModelFailure as failure:
            if not failure.retryable:
                raise
            guests = self._request_roster(request, request_id, 2)
        return self.repository.create(request.topic, request.expert_count, guests)
