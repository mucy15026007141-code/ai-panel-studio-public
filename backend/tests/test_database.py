import importlib.util
import sqlite3
from contextlib import closing
from uuid import UUID

import pytest


def storage_module():
    assert importlib.util.find_spec("panel_studio.database"), "SQLite initialization and constraints are not implemented"
    from panel_studio import database

    return database


def test_initialization_creates_all_tables_and_enables_integrity(tmp_path):
    database = storage_module()
    path = tmp_path / "studio.sqlite3"
    database.initialize_database(path, seed=False)

    with closing(database.connect(path)) as connection:
        names = {row["name"] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        assert names == {"discussions", "guests", "messages", "discussion_insights", "discussion_events"}
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert 0 < connection.execute("PRAGMA busy_timeout").fetchone()[0] <= 10_000
        assert connection.execute("SELECT count(*) FROM discussions").fetchone()[0] == 0
        indexes = [row["name"] for row in connection.execute("PRAGMA index_list(discussions)")]
        assert ("status", "started_at", "id") in [
            tuple(row["name"] for row in connection.execute("SELECT name FROM pragma_index_info(?)", (name,)))
            for name in indexes
        ]
        assert any(row["unique"] and row["partial"] for row in connection.execute("PRAGMA index_list(guests)"))


def test_reinitialization_keeps_five_complete_drafts_and_preserves_existing_edits(tmp_path):
    database = storage_module()
    path = tmp_path / "studio.sqlite3"
    database.initialize_database(path)
    with closing(database.connect(path)) as connection:
        before = connection.execute("SELECT * FROM discussions ORDER BY id").fetchall()
        first_id = before[0]["id"]
        connection.execute("UPDATE discussions SET topic = ? WHERE id = ?", ("保留已有议题", first_id))
        connection.commit()

    database.initialize_database(path)
    with closing(database.connect(path)) as connection:
        after = connection.execute("SELECT * FROM discussions ORDER BY id").fetchall()
        assert len(after) >= 5
        assert [row["id"] for row in after] == [row["id"] for row in before]
        assert len({row["topic"] for row in after}) == len(after)
        assert after[0]["topic"] == "保留已有议题"
        for discussion in after:
            UUID(discussion["id"])
            assert discussion["status"] == "draft" and discussion["last_event_id"] == 0
            guests = connection.execute(
                "SELECT * FROM guests WHERE discussion_id = ? ORDER BY position", (discussion["id"],)
            ).fetchall()
            assert [guest["role"] for guest in guests] == ["host"] + ["expert"] * discussion["expert_count"]
            assert len({guest["color"].lower() for guest in guests}) == len(guests)
            assert [guest["position"] for guest in guests] == list(range(len(guests)))
            assert guests[0]["public_focus"] is None
            assert all(guest["stance"] == guest["public_focus"] for guest in guests[1:])
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()


def test_message_rejects_guest_from_another_discussion(tmp_path):
    database = storage_module()
    path = tmp_path / "studio.sqlite3"
    database.initialize_database(path)
    with closing(database.connect(path)) as connection:
        first, second = connection.execute(
            "SELECT discussion_id, id FROM guests WHERE role = 'expert' AND position = 1 ORDER BY discussion_id LIMIT 2"
        ).fetchall()
        sql = """INSERT INTO messages (discussion_id, seq, guest_id, kind, text, created_at)
                 VALUES (?, 1, ?, 'expert', '一条发言。', '2026-11-27T01:00:00Z')"""
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(sql, (first["discussion_id"], second["id"]))
        connection.execute(sql, (first["discussion_id"], first["id"]))
        assert connection.execute("SELECT count(*) FROM messages").fetchone()[0] == 1


def test_sqlite_rejects_invalid_room_status_counts_and_guest_fields(tmp_path):
    database = storage_module()
    path = tmp_path / "studio.sqlite3"
    database.initialize_database(path)
    with closing(database.connect(path)) as connection:
        discussion = connection.execute("SELECT id FROM discussions LIMIT 1").fetchone()[0]
        for update in ["expert_count = 7", "last_event_id = -1", "status = 'unknown'", "status = 'running'"]:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(f"UPDATE discussions SET {update} WHERE id = ?", (discussion,))
        for update in ["role = 'host'", "status = 'unknown'", "name = ' '", "color = 'blue'"]:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    f"UPDATE guests SET {update} WHERE discussion_id = ? AND position = 1", (discussion,)
                )


def test_sqlite_checks_event_kind_id_and_insight_json_shape(tmp_path):
    database = storage_module()
    path = tmp_path / "studio.sqlite3"
    database.initialize_database(path)
    with closing(database.connect(path)) as connection:
        discussion = connection.execute("SELECT id FROM discussions LIMIT 1").fetchone()[0]
        for event_id, kind in [(0, "guest.status"), (1, "internal.intent")]:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO discussion_events VALUES (?, ?, ?, '{}', '2026-11-27T01:00:00Z')",
                    (discussion, event_id, kind),
                )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO discussion_insights VALUES (?, '{}', '[]')", (discussion,))
