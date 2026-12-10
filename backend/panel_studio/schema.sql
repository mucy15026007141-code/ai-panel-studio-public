CREATE TABLE IF NOT EXISTS discussions (
    id TEXT PRIMARY KEY NOT NULL,
    topic TEXT NOT NULL CHECK (length(topic) BETWEEN 1 AND 200 AND topic = trim(topic) AND instr(topic, char(0)) = 0),
    expert_count INTEGER NOT NULL DEFAULT 4 CHECK (expert_count BETWEEN 2 AND 6),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'running', 'summarizing', 'completed', 'failed')),
    last_event_id INTEGER NOT NULL DEFAULT 0 CHECK (last_event_id >= 0),
    end_reason TEXT CHECK (end_reason IN ('turn_limit', 'time_limit', 'no_candidate')),
    error_code TEXT CHECK (error_code IN ('MODEL_ERROR', 'MODEL_TIMEOUT', 'DISCUSSION_INTERRUPTED', 'INTERNAL_ERROR')),
    summary_text TEXT,
    summary_source TEXT CHECK (summary_source IN ('model', 'fallback')),
    created_at TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT,
    CHECK (
        (status = 'draft' AND started_at IS NULL AND last_event_id = 0)
        OR (status <> 'draft' AND started_at IS NOT NULL)
    ),
    CHECK ((status IN ('completed', 'failed')) = (ended_at IS NOT NULL)),
    CHECK ((status IN ('summarizing', 'completed')) = (end_reason IS NOT NULL)),
    CHECK ((status = 'failed') = (error_code IS NOT NULL)),
    CHECK ((status = 'completed') = (summary_text IS NOT NULL) AND
           (status = 'completed') = (summary_source IS NOT NULL)),
    CHECK (summary_text IS NULL OR length(trim(summary_text)) > 0)
) STRICT;

CREATE INDEX IF NOT EXISTS discussions_status_started_id
    ON discussions(status, started_at, id);

CREATE TABLE IF NOT EXISTS guests (
    id TEXT PRIMARY KEY NOT NULL,
    discussion_id TEXT NOT NULL REFERENCES discussions(id),
    role TEXT NOT NULL CHECK (role IN ('host', 'expert')),
    position INTEGER NOT NULL CHECK (position BETWEEN 0 AND 6),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    stance TEXT NOT NULL CHECK (length(trim(stance)) > 0),
    color TEXT NOT NULL COLLATE NOCASE
        CHECK (color GLOB '#[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]'),
    status TEXT NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'preparing', 'speaking')),
    public_focus TEXT,
    UNIQUE (discussion_id, id),
    UNIQUE (discussion_id, position),
    UNIQUE (discussion_id, color),
    CHECK ((role = 'host' AND position = 0 AND status = 'idle' AND public_focus IS NULL)
        OR (role = 'expert' AND position > 0 AND public_focus IS NOT NULL))
) STRICT;

CREATE UNIQUE INDEX IF NOT EXISTS guests_one_host
    ON guests(discussion_id) WHERE role = 'host';

CREATE TABLE IF NOT EXISTS messages (
    discussion_id TEXT NOT NULL REFERENCES discussions(id),
    seq INTEGER NOT NULL CHECK (seq >= 1),
    guest_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('opening', 'expert', 'follow_up')),
    text TEXT NOT NULL CHECK (length(trim(text)) > 0),
    created_at TEXT NOT NULL,
    PRIMARY KEY (discussion_id, seq),
    FOREIGN KEY (discussion_id, guest_id) REFERENCES guests(discussion_id, id)
) STRICT;

CREATE TABLE IF NOT EXISTS discussion_insights (
    discussion_id TEXT PRIMARY KEY NOT NULL REFERENCES discussions(id),
    consensus_json TEXT NOT NULL CHECK (CASE WHEN json_valid(consensus_json) THEN json_type(consensus_json) = 'array' ELSE 0 END),
    disagreements_json TEXT NOT NULL CHECK (CASE WHEN json_valid(disagreements_json) THEN json_type(disagreements_json) = 'array' ELSE 0 END)
) STRICT;

CREATE TABLE IF NOT EXISTS discussion_events (
    discussion_id TEXT NOT NULL REFERENCES discussions(id),
    event_id INTEGER NOT NULL CHECK (event_id >= 1),
    type TEXT NOT NULL CHECK (type IN ('discussion.status', 'guest.status', 'message.created', 'insights.updated', 'summary.ready')),
    payload_json TEXT NOT NULL CHECK (CASE WHEN json_valid(payload_json) THEN json_type(payload_json) = 'object' ELSE 0 END),
    created_at TEXT NOT NULL,
    PRIMARY KEY (discussion_id, event_id)
) STRICT;
