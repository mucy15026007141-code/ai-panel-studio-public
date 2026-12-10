import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .database import GuestPlan, connect, insert_draft, utc_now
from .errors import discussion_error
from .schemas import DiscussionListItem, DiscussionSnapshot

LIST_COLUMNS = "id, topic, expert_count, status, started_at"
DISCUSSION_COLUMNS = LIST_COLUMNS + ", created_at, ended_at, end_reason, error_code, summary_text, summary_source, last_event_id"


def _snapshot(connection: sqlite3.Connection, discussion_id: str) -> DiscussionSnapshot | None:
    row = connection.execute(
        f"SELECT {DISCUSSION_COLUMNS} FROM discussions WHERE id = ?", (discussion_id,)
    ).fetchone()
    if row is None:
        return None
    guests = connection.execute(
        """SELECT id, role, position, name, title, stance, color, status, public_focus
           FROM guests WHERE discussion_id = ? ORDER BY position""", (discussion_id,),
    )
    messages = connection.execute(
        """SELECT seq, guest_id, kind, text, created_at
           FROM messages WHERE discussion_id = ? ORDER BY seq""", (discussion_id,),
    )
    insights = connection.execute(
        "SELECT consensus_json, disagreements_json FROM discussion_insights WHERE discussion_id = ?", (discussion_id,)
    ).fetchone()
    record = dict(row)
    error_code = record.pop("error_code")
    summary_text = record.pop("summary_text")
    summary_source = record.pop("summary_source")
    return DiscussionSnapshot.model_validate({
        **record,
        "guests": [dict(guest) for guest in guests],
        "messages": [dict(message) for message in messages],
        "insights": {
            "consensus": json.loads(insights["consensus_json"]) if insights else [],
            "disagreements": json.loads(insights["disagreements_json"]) if insights else [],
        },
        "error": discussion_error(error_code) if error_code else None,
        "summary": {"text": summary_text, "source": summary_source} if summary_text is not None else None,
    })


class DiscussionRepository:
    def __init__(self, path: Path):
        self.path = path

    def list_active(self) -> list[DiscussionListItem]:
        with closing(connect(self.path)) as connection:
            rows = connection.execute(
                f"""SELECT {LIST_COLUMNS} FROM discussions
                    WHERE status IN ('running', 'summarizing') ORDER BY started_at DESC, id DESC"""
            )
            return [DiscussionListItem.model_validate(dict(row)) for row in rows]

    def get(self, discussion_id: str) -> DiscussionSnapshot | None:
        with closing(connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            return _snapshot(connection, discussion_id)

    def create(self, topic: str, expert_count: int, guests: Sequence[GuestPlan]) -> DiscussionSnapshot:
        discussion_id = str(uuid4())
        with closing(connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            insert_draft(connection, discussion_id, topic, expert_count, utc_now(), guests)
            snapshot = _snapshot(connection, discussion_id)
            if snapshot is None or len(snapshot.guests) != expert_count + 1:
                raise sqlite3.IntegrityError("Draft roster was not saved completely")
            return snapshot
