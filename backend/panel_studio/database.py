import json
import os
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

PACKAGE_DIR = Path(__file__).resolve().parent
COLORS = ("#EDAD61", "#85C69D", "#C5A5ED", "#76C8D6", "#EF9D92", "#AFC777", "#A2B7F1")
GuestPlan = tuple[str, str, str, str]


def database_path() -> Path:
    configured = os.environ.get("AI_PANEL_DB_PATH")
    return Path(configured) if configured else PACKAGE_DIR.parent / "data" / "panel-studio.sqlite3"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def insert_draft(
    connection: sqlite3.Connection,
    discussion_id: str,
    topic: str,
    expert_count: int,
    created_at: str,
    guests: Sequence[GuestPlan],
) -> None:
    if [guest[0] for guest in guests] != ["host", *(["expert"] * expert_count)]:
        raise ValueError("Expected one host followed by the configured number of experts.")

    connection.execute(
        "INSERT INTO discussions (id, topic, expert_count, created_at) VALUES (?, ?, ?, ?)",
        (discussion_id, topic, expert_count, created_at),
    )
    namespace = UUID(discussion_id)
    connection.executemany(
        """INSERT INTO guests (id, discussion_id, role, position, name, title, stance, color, public_focus)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                str(uuid5(namespace, f"guest:{position}")), discussion_id, role, position, name, title,
                stance, COLORS[position], stance if role == "expert" else None,
            )
            for position, (role, name, title, stance) in enumerate(guests)
        ],
    )


def _insert_missing_presets(connection: sqlite3.Connection, presets: list[dict]) -> None:
    created_at = utc_now()
    for preset in presets:
        discussion_id = str(uuid5(NAMESPACE_URL, "ai-panel-studio:preset:" + preset["key"]))
        exists = connection.execute("SELECT 1 FROM discussions WHERE id = ?", (discussion_id,)).fetchone()
        if exists is None:
            guests = preset["guests"]
            insert_draft(connection, discussion_id, preset["topic"], len(guests) - 1, created_at, guests)


def initialize_database(path: Path, *, seed: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = (PACKAGE_DIR / "schema.sql").read_text(encoding="utf-8")
    presets = json.loads((PACKAGE_DIR / "presets.json").read_text(encoding="utf-8")) if seed else []
    with closing(connect(path)) as connection, connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript("BEGIN IMMEDIATE;\n" + schema)
        _insert_missing_presets(connection, presets)
