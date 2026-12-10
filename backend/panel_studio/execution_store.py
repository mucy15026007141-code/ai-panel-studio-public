import json
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .database import connect, utc_now
from .errors import DiscussionNotFound, InvalidCursor, InvalidDiscussionState, discussion_error
from .model import ModelFailure
from .repository import LIST_COLUMNS
from .schemas import DiscussionListItem, EndReason, GuestStatus, Insights, Message, Summary

ACTIVE_STATES = ("running", "summarizing")
FailureCode = Literal["MODEL_ERROR", "MODEL_TIMEOUT", "DISCUSSION_INTERRUPTED", "INTERNAL_ERROR"]
HostKind = Literal["opening", "follow_up"]
BudgetCheck = Callable[[], None]


@dataclass(frozen=True)
class EventBatch:
    last_event_id: int
    terminal: bool
    events: list[dict]


def _read_events(db: sqlite3.Connection, room: str, after: int) -> list[dict]:
    rows = db.execute(
        """SELECT event_id, type, created_at, payload_json FROM discussion_events
           WHERE discussion_id=? AND event_id>? ORDER BY event_id""", (room, after),
    )
    return [
        {"discussion_id": room, "event_id": row["event_id"], "type": row["type"],
         "created_at": row["created_at"], "payload": json.loads(row["payload_json"])}
        for row in rows
    ]


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _event(db: sqlite3.Connection, room: str, kind: str, payload: dict) -> None:
    cursor = db.execute(
        "UPDATE discussions SET last_event_id = last_event_id + 1 WHERE id = ? RETURNING last_event_id",
        (room,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO discussion_events(discussion_id,event_id,type,payload_json,created_at) VALUES (?,?,?,?,?)",
        (room, cursor, kind, _json(payload), utc_now()),
    )


def _state(db: sqlite3.Connection, room: str) -> str:
    row = db.execute("SELECT status FROM discussions WHERE id = ?", (room,)).fetchone()
    if row is None:
        raise DiscussionNotFound
    return row["status"]


def _require_state(db: sqlite3.Connection, room: str, expected: str) -> None:
    if _state(db, room) != expected:
        raise InvalidDiscussionState


def _status_event(db: sqlite3.Connection, room: str) -> None:
    payload = dict(db.execute(
        "SELECT status, started_at, ended_at, end_reason, error_code FROM discussions WHERE id = ?", (room,),
    ).fetchone())
    code = payload.pop("error_code")
    payload["error"] = discussion_error(code).model_dump() if code else None
    _event(db, room, "discussion.status", payload)


def _guest_event(db: sqlite3.Connection, room: str, guest: str, status: GuestStatus, focus: str) -> None:
    _event(db, room, "guest.status", {"guest_id": guest, "status": status, "public_focus": focus})


def _set_guest_status(
    db: sqlite3.Connection, room: str, guest: str, status: GuestStatus, *, expected: GuestStatus | None = None,
) -> None:
    guest_row = db.execute(
        "SELECT status, public_focus FROM guests WHERE discussion_id = ? AND id = ? AND role = 'expert'",
        (room, guest),
    ).fetchone()
    if guest_row is None or (expected is not None and guest_row["status"] != expected):
        raise InvalidDiscussionState
    if guest_row["status"] != status:
        db.execute("UPDATE guests SET status = ? WHERE discussion_id = ? AND id = ?", (status, room, guest))
        _guest_event(db, room, guest, status, guest_row["public_focus"])


def _reset_guests(db: sqlite3.Connection, room: str) -> None:
    rows = db.execute(
        "SELECT id FROM guests WHERE discussion_id = ? AND status <> 'idle' ORDER BY position", (room,),
    ).fetchall()
    for row in rows:
        _set_guest_status(db, room, row["id"], "idle")


def _record_message(db: sqlite3.Connection, room: str, guest: str, kind: str, text: str) -> Message:
    seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE discussion_id = ?", (room,)).fetchone()[0]
    message = Message(seq=seq, guest_id=guest, kind=kind, text=text, created_at=utc_now())
    db.execute(
        "INSERT INTO messages(discussion_id,seq,guest_id,kind,text,created_at) VALUES (?,?,?,?,?,?)",
        (room, seq, guest, kind, text, message.created_at),
    )
    _event(db, room, "message.created", message.model_dump(mode="json"))
    return message


def _replace_insights(db: sqlite3.Connection, room: str, insights: Insights) -> None:
    prior = db.execute(
        "SELECT consensus_json, disagreements_json FROM discussion_insights WHERE discussion_id = ?", (room,),
    ).fetchone()
    current = insights.model_dump()
    old = {
        "consensus": json.loads(prior["consensus_json"]) if prior else [],
        "disagreements": json.loads(prior["disagreements_json"]) if prior else [],
    }
    if current == old:
        return
    db.execute(
        """INSERT INTO discussion_insights(discussion_id,consensus_json,disagreements_json) VALUES (?,?,?)
           ON CONFLICT(discussion_id) DO UPDATE SET consensus_json=excluded.consensus_json,
           disagreements_json=excluded.disagreements_json""",
        (room, _json(current["consensus"]), _json(current["disagreements"])),
    )
    _event(db, room, "insights.updated", current)


def _fail_room(db: sqlite3.Connection, room: str, code: FailureCode) -> None:
    _reset_guests(db, room)
    db.execute(
        "UPDATE discussions SET status='failed', ended_at=?, end_reason=NULL, error_code=? WHERE id=?",
        (utc_now(), code, room),
    )
    _status_event(db, room)


class ExecutionStore:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _write(self, check_budget: BudgetCheck | None = None) -> Iterator[sqlite3.Connection]:
        with closing(connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if check_budget is not None:
                check_budget()
            yield db

    def claim(self, room: str, *, model_ready: bool) -> tuple[DiscussionListItem, bool]:
        with self._write() as db:
            row = db.execute(f"SELECT {LIST_COLUMNS} FROM discussions WHERE id = ?", (room,)).fetchone()
            if row is None:
                raise DiscussionNotFound
            if row["status"] in ACTIVE_STATES:
                return DiscussionListItem.model_validate(dict(row)), False
            if row["status"] != "draft":
                raise InvalidDiscussionState
            if not model_ready:
                raise ModelFailure("MODEL_NOT_CONFIGURED", retryable=False)
            started = utc_now()
            db.execute("UPDATE discussions SET status='running', started_at=? WHERE id=?", (started, room))
            _status_event(db, room)
            return DiscussionListItem.model_validate({**dict(row), "status": "running", "started_at": started}), True

    def record_host(self, room: str, kind: HostKind, text: str, check_budget: BudgetCheck | None = None) -> Message:
        with self._write(check_budget) as db:
            _require_state(db, room, "running")
            host = db.execute("SELECT id FROM guests WHERE discussion_id=? AND role='host'", (room,)).fetchone()
            if host is None:
                raise InvalidDiscussionState
            return _record_message(db, room, host["id"], kind, text)

    def update_focus(self, room: str, focuses: Mapping[str, str], check_budget: BudgetCheck | None = None) -> None:
        with self._write(check_budget) as db:
            _require_state(db, room, "running")
            for guest, focus in focuses.items():
                row = db.execute(
                    """UPDATE guests SET public_focus=? WHERE discussion_id=? AND id=? AND role='expert'
                       AND public_focus<>? RETURNING status""", (focus, room, guest, focus),
                ).fetchone()
                if row is not None:
                    _guest_event(db, room, guest, row["status"], focus)

    def prepare(self, room: str, guest: str, check_budget: BudgetCheck | None = None) -> None:
        with self._write(check_budget) as db:
            _require_state(db, room, "running")
            _set_guest_status(db, room, guest, "preparing", expected="idle")

    def record_expert(self, room: str, guest: str, text: str, check_budget: BudgetCheck | None = None) -> Message:
        with self._write(check_budget) as db:
            _require_state(db, room, "running")
            _set_guest_status(db, room, guest, "speaking", expected="preparing")
            return _record_message(db, room, guest, "expert", text)

    def finish_turn(self, room: str, guest: str, insights: Insights, check_budget: BudgetCheck | None = None) -> None:
        with self._write(check_budget) as db:
            _require_state(db, room, "running")
            _set_guest_status(db, room, guest, "idle")
            _replace_insights(db, room, insights)

    def summarize(self, room: str, reason: EndReason) -> None:
        with self._write() as db:
            _require_state(db, room, "running")
            _reset_guests(db, room)
            db.execute("UPDATE discussions SET status='summarizing', end_reason=? WHERE id=?", (reason, room))
            _status_event(db, room)

    def complete(self, room: str, summary: Summary) -> None:
        with self._write() as db:
            _require_state(db, room, "summarizing")
            _event(db, room, "summary.ready", summary.model_dump())
            db.execute(
                "UPDATE discussions SET status='completed', summary_text=?, summary_source=?, ended_at=? WHERE id=?",
                (summary.text, summary.source, utc_now(), room),
            )
            _status_event(db, room)

    def fail(self, room: str, code: FailureCode) -> None:
        with self._write() as db:
            if _state(db, room) in ACTIVE_STATES:
                _fail_room(db, room, code)

    def recover_interrupted(self) -> None:
        with closing(connect(self.path)) as db:
            rooms = db.execute("SELECT id FROM discussions WHERE status IN ('running','summarizing')").fetchall()
        for room in rooms:
            self.fail(room["id"], "DISCUSSION_INTERRUPTED")

    def read_events(self, room: str, after: int = 0) -> list[dict]:
        with closing(connect(self.path)) as db:
            return _read_events(db, room, after)

    def read_event_batch(self, room: str, after: int) -> EventBatch:
        with closing(connect(self.path)) as db, db:
            db.execute("BEGIN")
            row = db.execute("SELECT status, last_event_id FROM discussions WHERE id=?", (room,)).fetchone()
            if row is None:
                raise DiscussionNotFound
            if row["status"] == "draft":
                raise InvalidDiscussionState
            if not 0 <= after <= row["last_event_id"]:
                raise InvalidCursor
            events = _read_events(db, room, after)
            return EventBatch(row["last_event_id"], row["status"] not in ACTIVE_STATES, events)
