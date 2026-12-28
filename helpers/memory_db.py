import atexit
import json as _json
import os
import shutil
import sqlite3
import threading
import typing
import uuid
from datetime import datetime, timedelta

from helpers.paths import repo_path

# WONY_DB_FILE is for the tests (tests/__init__.py): an environment variable
# reaches the processes they start too, which patching this name would not.
_DB_FILE = os.environ.get("WONY_DB_FILE") or repo_path("wony.db")
_lock = threading.Lock()
_conn: typing.Optional[sqlite3.Connection] = None
_fts_available: bool = False

SESSION_ID: str = str(uuid.uuid4())[:12]


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        with _lock:
            if _conn is None:
                conn = sqlite3.connect(_DB_FILE, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                try:
                    # Writes go to a side log: each no longer rewrites a journal and
                    # waits for the disk. A power cut can lose the last moments'
                    # writes, never the database.
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=NORMAL")
                except sqlite3.OperationalError:
                    pass  # a folder that cannot hold the side files
                _init_schema(conn)
                _conn = conn
                atexit.register(close)
    return _conn


def _init_schema(conn: sqlite3.Connection) -> None:
    global _fts_available
    conn.execute("""
        CREATE TABLE IF NOT EXISTS turns (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id      TEXT NOT NULL,
            ts              TEXT NOT NULL,
            user_text       TEXT NOT NULL,
            assistant_text  TEXT
        )
    """)
    # Add calls column if it doesn't exist yet (migration for existing DBs)
    try:
        conn.execute("ALTER TABLE turns ADD COLUMN calls TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists
    # "" for an exchange the user started; otherwise the notify() source of
    # something Wony said on its own, which has no user words (user_text "").
    try:
        conn.execute("ALTER TABLE turns ADD COLUMN source TEXT NOT NULL DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    conn.execute("""
        CREATE TABLE IF NOT EXISTS facts (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            ts    TEXT NOT NULL
        )
    """)
    # Where a fact came from: "" for one the user asked to store, "auto" for one
    # helpers/learn.py distilled out of past conversations. A wrong auto-learned
    # fact is the failure mode that matters, and it cannot be reviewed without
    # knowing which facts were never actually stated.
    try:
        conn.execute("ALTER TABLE facts ADD COLUMN source TEXT NOT NULL DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    # Small internal key/value store — cursors and watermarks for background
    # passes. Deliberately not `facts`: those ride along in every system prompt.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS kv (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    # Named sequences of steps, in the user's own words, run through the agent.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS routines (
            name       TEXT PRIMARY KEY,
            steps      TEXT NOT NULL,
            created_ts TEXT NOT NULL,
            updated_ts TEXT NOT NULL
        )
    """)
    # Written lists — shopping, todo, ideas. Separate from `facts`: a fact is a
    # single value keyed by name, a list is an ordered bag of lines that grows.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notes (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            list_name TEXT NOT NULL,
            text      TEXT NOT NULL,
            ts        TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_notes_list ON notes(list_name)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS reminders (
            id             TEXT PRIMARY KEY,
            text           TEXT NOT NULL,
            when_str       TEXT,
            trigger_type   TEXT NOT NULL,
            trigger_kwargs TEXT NOT NULL,
            created_ts     TEXT NOT NULL,
            action         TEXT
        )
    """)
    try:
        conn.execute("ALTER TABLE reminders ADD COLUMN action TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    # How a repeating timer repeats, and when it is next due (JSON).
    try:
        conn.execute("ALTER TABLE reminders ADD COLUMN extra TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    # Proactive messages (a timer firing, a poller finding something). Persisted
    # because nobody is necessarily at the machine when one arrives.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            ts           TEXT NOT NULL,
            kind         TEXT NOT NULL DEFAULT 'info',
            source       TEXT NOT NULL DEFAULT '',
            text         TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0
        )
    """)
    # What the user asked to be told about (helpers/watches.py), each as JSON.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS watches (
            id   TEXT PRIMARY KEY,
            data TEXT NOT NULL
        )
    """)
    # Long work running in the background (helpers/errands.py), and the calls it
    # waits for the user to allow (helpers/approvals.py).
    conn.execute("""
        CREATE TABLE IF NOT EXISTS errands (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            ts     TEXT NOT NULL,
            data   TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS meetings (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            ts     TEXT NOT NULL,
            data   TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS approvals (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            errand_id INTEGER NOT NULL,
            status    TEXT NOT NULL,
            ts        TEXT NOT NULL,
            data      TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mcp_servers (
            name         TEXT PRIMARY KEY,
            transport    TEXT NOT NULL DEFAULT 'stdio',
            command      TEXT,
            args         TEXT,
            env          TEXT,
            url          TEXT,
            oauth_tokens TEXT,
            enabled      INTEGER NOT NULL DEFAULT 1,
            created_ts   TEXT NOT NULL,
            updated_ts   TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS embeddings (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT NOT NULL,
            ref_id      INTEGER,
            ref_key     TEXT,
            text        TEXT NOT NULL,
            vector      BLOB NOT NULL,
            ts          TEXT NOT NULL
        )
    """)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_emb_turn "
        "ON embeddings(source_type, ref_id) WHERE ref_id IS NOT NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_emb_keyed "
        "ON embeddings(source_type, ref_key) WHERE ref_key IS NOT NULL"
    )
    # The one floor plan on the Smart home page. A single row, so a picture and
    # the positions on it can never get out of step. Positions are fractions of
    # the picture, which is why replacing it keeps them.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_map (
            id         INTEGER PRIMARY KEY CHECK (id = 1),
            image      BLOB NOT NULL,
            mime       TEXT NOT NULL,
            width      INTEGER NOT NULL,
            height     INTEGER NOT NULL,
            placements TEXT NOT NULL DEFAULT '[]',
            updated    REAL NOT NULL
        )
    """)
    try:
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts
            USING fts5(user_text, assistant_text, content='turns', content_rowid='id')
        """)
        _fts_available = True
    except sqlite3.OperationalError:
        _fts_available = False
    conn.commit()


def insert_turn(
    user_text: str,
    assistant_text: str,
    calls: typing.Optional[typing.List[typing.Dict[str, typing.Any]]] = None,
    source: str = "",
) -> typing.Optional[int]:
    """Insert a conversation turn and return its row id."""
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    calls_json = _json.dumps(calls) if calls else None
    with _lock:
        cur = conn.execute(
            "INSERT INTO turns (session_id, ts, user_text, assistant_text, calls, source)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (SESSION_ID, ts, user_text, assistant_text or "", calls_json, source),
        )
        row_id = cur.lastrowid
        if _fts_available:
            try:
                conn.execute(
                    "INSERT INTO turns_fts(rowid, user_text, assistant_text) VALUES (?, ?, ?)",
                    (row_id, user_text, assistant_text or ""),
                )
            except sqlite3.OperationalError:
                pass
        conn.commit()
        return row_id


def _fts_query(keyword: str) -> str:
    """Turn a user phrase into a safe FTS5 query: every word quoted, ANDed.

    A raw keyword is FTS5 *syntax*, so an apostrophe, a quote, a hyphen or a
    bare `AND` either changes the meaning of the search or raises and silently
    demotes it to the slower LIKE scan. Quoting each token keeps the words
    literal while preserving the implicit-AND behaviour users expect.
    """
    words = [w.replace('"', "") for w in keyword.split()]
    return " ".join(f'"{w}"' for w in words if w)


def search_turns(
    keyword: str,
    days_back: int = 30,
    limit: int = 5,
) -> typing.List[typing.Dict]:
    conn = _get_conn()
    cutoff = (datetime.now() - timedelta(days=days_back)).isoformat(timespec="seconds")
    match = _fts_query(keyword)
    with _lock:
        if _fts_available and match:
            try:
                rows = conn.execute(
                    """
                    SELECT t.id, t.session_id, t.ts, t.user_text, t.assistant_text, t.source
                    FROM turns t
                    JOIN turns_fts f ON t.id = f.rowid
                    WHERE turns_fts MATCH ? AND t.ts >= ?
                    ORDER BY t.id DESC
                    LIMIT ?
                    """,
                    (match, cutoff, limit),
                ).fetchall()
                return [dict(r) for r in rows]
            except sqlite3.OperationalError:
                pass
        pattern = f"%{keyword}%"
        rows = conn.execute(
            """
            SELECT id, session_id, ts, user_text, assistant_text, source
            FROM turns
            WHERE (user_text LIKE ? OR assistant_text LIKE ?) AND ts >= ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (pattern, pattern, cutoff, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def turns_on_date(date_str: str, limit: int = 50) -> typing.List[typing.Dict]:
    """The last `limit` exchanges of that day, oldest first."""
    conn = _get_conn()
    day = _normalize_date(date_str)
    with _lock:
        rows = conn.execute(
            # id, not ts: timestamps are second-resolution, so several turns in
            # the same second would come back in arbitrary order. Selected
            # newest-first so the limit keeps the end of the day, then reversed
            # back into reading order.
            "SELECT id, session_id, ts, user_text, assistant_text, source FROM turns "
            "WHERE ts LIKE ? ORDER BY id DESC LIMIT ?",
            (f"{day}%", limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]


_TURN_COLUMNS = "id, session_id, ts, user_text, assistant_text, calls, source"


def _turns(rows: typing.Iterable[sqlite3.Row]) -> typing.List[typing.Dict]:
    result = []
    for r in rows:
        d = dict(r)
        raw_calls = d.get("calls")
        try:
            d["calls"] = _json.loads(raw_calls) if raw_calls else []
        except Exception:
            d["calls"] = []
        result.append(d)
    return result


def recent_turns(
    limit: int = 10, asked_only: bool = False, since_id: typing.Optional[int] = None,
) -> typing.List[typing.Dict]:
    """The last `limit` turns, oldest first. asked_only leaves out what Wony
    said on its own, before the limit is counted. With since_id, the first
    `limit` turns after that one instead, for reading a backlog in order."""
    conn = _get_conn()
    where = ["COALESCE(source, '') = ''"] if asked_only else []
    params: typing.List[int] = []
    if since_id is not None:
        where.append("id > ?")
        params.append(since_id)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    order = "DESC" if since_id is None else "ASC"
    with _lock:
        rows = conn.execute(
            f"SELECT {_TURN_COLUMNS} FROM turns{clause} ORDER BY id {order} LIMIT ?",
            (*params, limit),
        ).fetchall()
    return _turns(reversed(rows) if since_id is None else rows)


def turns_by_ids(ids: typing.Sequence[int]) -> typing.List[typing.Dict]:
    """These turns, in the order asked for; an id that is gone is left out."""
    if not ids:
        return []
    conn = _get_conn()
    marks = ",".join("?" * len(ids))
    with _lock:
        rows = conn.execute(
            f"SELECT {_TURN_COLUMNS} FROM turns WHERE id IN ({marks})", tuple(ids),
        ).fetchall()
    found = {turn["id"]: turn for turn in _turns(rows)}
    return [found[i] for i in ids if i in found]


_CLEARED_KV = "chat.cleared_after"


def mark_chat_cleared() -> None:
    """Hide every turn so far from the chat window and a restart's seeded
    context — without deleting them: `recall` still finds them. Clearing only
    in memory meant a reload put the whole conversation straight back."""
    latest = recent_turns(1)
    set_kv(_CLEARED_KV, str(latest[0]["id"]) if latest else "0")


def visible_turns(limit: int = 10) -> typing.List[typing.Dict]:
    """recent_turns() minus whatever the user cleared from the chat."""
    cleared = int(get_kv(_CLEARED_KV, "0") or 0)
    return [t for t in recent_turns(limit) if t["id"] > cleared]


# ------------------------------------------------------------------ facts (profile store)

def get_fact(key: str) -> typing.Optional[str]:
    conn = _get_conn()
    with _lock:
        row = conn.execute("SELECT value FROM facts WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def set_fact(key: str, value: str, source: str = "") -> None:
    """Store a fact. `source` is "auto" for one distilled from past conversations.

    Restating a fact overwrites its source too, so a fact the user has since
    confirmed out loud stops being marked as guessed.
    """
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    with _lock:
        conn.execute(
            "INSERT INTO facts (key, value, ts, source) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts,"
            " source=excluded.source",
            (key, value, ts, source),
        )
        conn.commit()


def remove_fact(key: str) -> bool:
    conn = _get_conn()
    with _lock:
        cur = conn.execute("DELETE FROM facts WHERE key = ?", (key,))
        conn.commit()
        return cur.rowcount > 0


def all_facts() -> typing.Dict[str, str]:
    conn = _get_conn()
    with _lock:
        rows = conn.execute("SELECT key, value FROM facts ORDER BY key").fetchall()
        return {r["key"]: r["value"] for r in rows}


def all_facts_with_source() -> typing.List[typing.Dict[str, str]]:
    """Every fact plus where it came from, for the review surfaces."""
    conn = _get_conn()
    with _lock:
        rows = conn.execute(
            "SELECT key, value, ts, source FROM facts ORDER BY key"
        ).fetchall()
        return [dict(r) for r in rows]


def count_facts(source: str) -> int:
    conn = _get_conn()
    with _lock:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM facts WHERE source = ?", (source,)
        ).fetchone()
        return int(row["n"])


def import_facts_from_dict(data: typing.Dict[str, str]) -> None:
    """Bulk-insert facts without overwriting existing keys."""
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    with _lock:
        for key, value in data.items():
            conn.execute(
                "INSERT OR IGNORE INTO facts (key, value, ts) VALUES (?, ?, ?)",
                (key, str(value), ts),
            )
        conn.commit()


# ------------------------------------------------------------------ notes (written lists)

def add_note(list_name: str, text: str) -> int:
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    with _lock:
        cur = conn.execute(
            "INSERT INTO notes (list_name, text, ts) VALUES (?, ?, ?)",
            (list_name, text, ts),
        )
        conn.commit()
        return cur.lastrowid


def list_notes(list_name: str) -> typing.List[typing.Dict]:
    """One list, oldest first — the order things were added is the reading order."""
    conn = _get_conn()
    with _lock:
        rows = conn.execute(
            "SELECT id, list_name, text, ts FROM notes WHERE list_name = ? ORDER BY id",
            (list_name,),
        ).fetchall()
        return [dict(r) for r in rows]


def remove_note(list_name: str, text: str) -> typing.Optional[str]:
    """Delete one item by (case-insensitive) substring. Returns what was removed.

    Substring, not equality: the item was dictated ("two pints of milk") and is
    being ticked off by whatever the user calls it now ("milk").
    """
    conn = _get_conn()
    with _lock:
        row = conn.execute(
            "SELECT id, text FROM notes WHERE list_name = ? AND lower(text) LIKE ? ORDER BY id",
            (list_name, f"%{text.lower()}%"),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM notes WHERE id = ?", (row["id"],))
        conn.commit()
        return row["text"]


def delete_note(note_id: int) -> bool:
    conn = _get_conn()
    with _lock:
        cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.commit()
        return cur.rowcount > 0


def clear_notes(list_name: str) -> int:
    conn = _get_conn()
    with _lock:
        cur = conn.execute("DELETE FROM notes WHERE list_name = ?", (list_name,))
        conn.commit()
        return cur.rowcount


def note_lists() -> typing.Dict[str, int]:
    """Every list that has something on it, with how many items."""
    conn = _get_conn()
    with _lock:
        rows = conn.execute(
            "SELECT list_name, COUNT(*) AS n FROM notes GROUP BY list_name ORDER BY list_name"
        ).fetchall()
        return {r["list_name"]: r["n"] for r in rows}


# ------------------------------------------------------------------ kv (internal watermarks)

def get_kv(key: str, default: str = "") -> str:
    conn = _get_conn()
    with _lock:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_kv(key: str, value: str) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        conn.commit()


# ------------------------------------------------------------------ routines

def save_routine(name: str, steps: str) -> None:
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    with _lock:
        conn.execute(
            "INSERT INTO routines (name, steps, created_ts, updated_ts) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(name) DO UPDATE SET steps=excluded.steps, updated_ts=excluded.updated_ts",
            (name, steps, ts, ts),
        )
        conn.commit()


def get_routine(name: str) -> typing.Optional[typing.Dict]:
    conn = _get_conn()
    with _lock:
        row = conn.execute(
            "SELECT name, steps, created_ts, updated_ts FROM routines WHERE name = ?",
            (name,),
        ).fetchone()
        return dict(row) if row else None


def all_routines() -> typing.List[typing.Dict]:
    conn = _get_conn()
    with _lock:
        rows = conn.execute(
            "SELECT name, steps, created_ts, updated_ts FROM routines ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]


def delete_routine(name: str) -> bool:
    conn = _get_conn()
    with _lock:
        cur = conn.execute("DELETE FROM routines WHERE name = ?", (name,))
        conn.commit()
        return cur.rowcount > 0


# ------------------------------------------------------------------ reminders

# What a timer remembers beyond the columns of its own: see modules/scheduler.py.
_REMINDER_EXTRA = ("repeat", "days", "every", "due", "missed")


def save_reminder(meta: typing.Dict) -> None:
    import json as _json
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    action = meta.get("action")
    extra = {key: meta[key] for key in _REMINDER_EXTRA if key in meta}
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO reminders"
            " (id, text, when_str, trigger_type, trigger_kwargs, created_ts, action, extra)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                meta["id"],
                meta["text"],
                meta.get("when_str", ""),
                meta["trigger_type"],
                _json.dumps(meta.get("trigger_kwargs", {})),
                ts,
                _json.dumps(action) if action else None,
                _json.dumps(extra),
            ),
        )
        conn.commit()


def delete_reminder(reminder_id: str) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        conn.commit()


def all_reminders() -> typing.List[typing.Dict]:
    import json as _json
    conn = _get_conn()
    with _lock:
        rows = conn.execute(
            "SELECT id, text, when_str, trigger_type, trigger_kwargs, created_ts, action, extra FROM reminders"
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            try:
                d.update(_json.loads(d.pop("extra") or "{}"))
            except Exception:
                pass
            try:
                d["trigger_kwargs"] = _json.loads(d["trigger_kwargs"])
            except Exception:
                d["trigger_kwargs"] = {}
            try:
                d["action"] = _json.loads(d["action"]) if d.get("action") else None
            except Exception:
                d["action"] = None
            result.append(d)
        return result


# ------------------------------------------------------------------ notifications

def insert_notification(text: str, kind: str = "info", source: str = "", ts: str = "") -> typing.Dict:
    """Store a proactive message and return the stored row."""
    conn = _get_conn()
    ts = ts or datetime.now().isoformat(timespec="seconds")
    with _lock:
        cur = conn.execute(
            "INSERT INTO notifications (ts, kind, source, text) VALUES (?, ?, ?, ?)",
            (ts, kind, source, text),
        )
        conn.commit()
        row_id = cur.lastrowid
    return {
        "id": row_id,
        "ts": ts,
        "kind": kind,
        "source": source,
        "text": text,
        "acknowledged": False,
    }


def all_notifications(
    include_acknowledged: bool = False,
    limit: int = 50,
) -> typing.List[typing.Dict]:
    """Newest first. Unacknowledged only unless asked otherwise."""
    conn = _get_conn()
    query = "SELECT id, ts, kind, source, text, acknowledged FROM notifications"
    if not include_acknowledged:
        query += " WHERE acknowledged = 0"
    query += " ORDER BY id DESC LIMIT ?"
    with _lock:
        rows = conn.execute(query, (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["acknowledged"] = bool(d["acknowledged"])
        out.append(d)
    return out


def acknowledge_notification(notification_id: int) -> bool:
    """Mark one notification read. False if no such row."""
    conn = _get_conn()
    with _lock:
        cur = conn.execute(
            "UPDATE notifications SET acknowledged = 1 WHERE id = ?",
            (notification_id,),
        )
        conn.commit()
        return cur.rowcount > 0


def acknowledge_all_notifications() -> int:
    """Mark every unread notification read. Returns how many were cleared."""
    conn = _get_conn()
    with _lock:
        cur = conn.execute(
            "UPDATE notifications SET acknowledged = 1 WHERE acknowledged = 0"
        )
        conn.commit()
        return cur.rowcount


# ------------------------------------------------------------------ mcp servers

def upsert_mcp_server(record: typing.Dict) -> None:
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    with _lock:
        conn.execute(
            """
            INSERT INTO mcp_servers (name, transport, command, args, env, url, oauth_tokens, enabled, created_ts, updated_ts)
            VALUES (:name, :transport, :command, :args, :env, :url, :oauth_tokens, :enabled, :created_ts, :updated_ts)
            ON CONFLICT(name) DO UPDATE SET
                transport=excluded.transport, command=excluded.command, args=excluded.args,
                env=excluded.env, url=excluded.url, oauth_tokens=excluded.oauth_tokens,
                enabled=excluded.enabled, updated_ts=excluded.updated_ts
            """,
            {
                "name": record["name"],
                "transport": record.get("transport", "stdio"),
                "command": record.get("command") or None,
                "args": record.get("args") or "[]",
                "env": record.get("env") or "{}",
                "url": record.get("url") or None,
                "oauth_tokens": record.get("oauth_tokens") or None,
                "enabled": int(record.get("enabled", 1)),
                "created_ts": record.get("created_ts", ts),
                "updated_ts": ts,
            },
        )
        conn.commit()


def get_mcp_server(name: str) -> typing.Optional[typing.Dict]:
    conn = _get_conn()
    with _lock:
        row = conn.execute(
            "SELECT * FROM mcp_servers WHERE name = ?", (name,)
        ).fetchone()
        return dict(row) if row else None


def delete_mcp_server(name: str) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute("DELETE FROM mcp_servers WHERE name = ?", (name,))
        conn.commit()


def all_mcp_servers(enabled_only: bool = False) -> typing.List[typing.Dict]:
    conn = _get_conn()
    with _lock:
        if enabled_only:
            rows = conn.execute(
                "SELECT * FROM mcp_servers WHERE enabled = 1 ORDER BY name"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM mcp_servers ORDER BY name"
            ).fetchall()
        return [dict(r) for r in rows]


def set_mcp_server_tokens(name: str, tokens: typing.Dict) -> None:
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    with _lock:
        conn.execute(
            "UPDATE mcp_servers SET oauth_tokens = ?, updated_ts = ? WHERE name = ?",
            (_json.dumps(tokens), ts, name),
        )
        conn.commit()


# ------------------------------------------------------------------ embeddings

def upsert_embedding(
    source_type: str,
    ref_id: typing.Optional[int],
    ref_key: typing.Optional[str],
    text: str,
    vector: bytes,
) -> None:
    conn = _get_conn()
    ts = datetime.now().isoformat(timespec="seconds")
    # idx_emb_* are partial unique indexes: ON CONFLICT must repeat their WHERE clause, or
    # every insert fails (and the fire-and-forget callers swallow it).
    if ref_id is not None:
        conflict = "ON CONFLICT(source_type, ref_id) WHERE ref_id IS NOT NULL"
    else:
        conflict = "ON CONFLICT(source_type, ref_key) WHERE ref_key IS NOT NULL"
    with _lock:
        conn.execute(
            f"""
            INSERT INTO embeddings (source_type, ref_id, ref_key, text, vector, ts)
            VALUES (?, ?, ?, ?, ?, ?)
            {conflict} DO UPDATE SET
                text=excluded.text, vector=excluded.vector, ts=excluded.ts
            """,
            (source_type, ref_id, ref_key, text, vector, ts),
        )
        conn.commit()


def all_embeddings(
    source_types: typing.Optional[typing.List[str]] = None,
    with_text: bool = True,
) -> typing.List[typing.Dict]:
    """with_text=False leaves the passages behind: a search compares vectors and
    needs the words of the few it picks (embedding_texts)."""
    conn = _get_conn()
    columns = "id, source_type, ref_id, ref_key, vector" + (", text" if with_text else "")
    with _lock:
        if source_types:
            placeholders = ",".join("?" * len(source_types))
            rows = conn.execute(
                f"SELECT {columns} FROM embeddings WHERE source_type IN ({placeholders})",
                source_types,
            ).fetchall()
        else:
            rows = conn.execute(f"SELECT {columns} FROM embeddings").fetchall()
        return [dict(r) for r in rows]


def embedding_texts(ids: typing.Sequence[int]) -> typing.Dict[int, str]:
    if not ids:
        return {}
    conn = _get_conn()
    placeholders = ",".join("?" * len(ids))
    with _lock:
        rows = conn.execute(
            f"SELECT id, text FROM embeddings WHERE id IN ({placeholders})", list(ids)
        ).fetchall()
    return {r["id"]: r["text"] for r in rows}


def embedding_keys(source_type: str) -> typing.List[str]:
    conn = _get_conn()
    with _lock:
        rows = conn.execute(
            "SELECT ref_key FROM embeddings WHERE source_type = ?", (source_type,)
        ).fetchall()
    return [str(r["ref_key"] or "") for r in rows]


def prune_old(days: int) -> None:
    """Drop notifications, and what tools returned, older than `days`. What was
    said stays."""
    conn = _get_conn()
    cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    with _lock:
        conn.execute("DELETE FROM notifications WHERE ts < ?", (cutoff,))
        conn.execute("UPDATE turns SET calls = NULL WHERE calls IS NOT NULL AND ts < ?", (cutoff,))
        finished = "status IN ('done', 'failed', 'stopped') AND ts < ?"
        conn.execute(f"DELETE FROM approvals WHERE errand_id IN (SELECT id FROM errands WHERE {finished})", (cutoff,))
        conn.execute(f"DELETE FROM errands WHERE {finished}", (cutoff,))
        conn.commit()


def delete_embeddings_by_key_prefix(source_type: str, prefix: str) -> None:
    """Delete every embedding whose ref_key starts with `prefix`.

    Documents are stored as `<path>#<chunk>` keys, so re-indexing a file must
    clear its old chunks — otherwise a shortened document keeps answering from
    text it no longer contains.
    """
    conn = _get_conn()
    with _lock:
        conn.execute(
            "DELETE FROM embeddings WHERE source_type = ? AND ref_key LIKE ? ESCAPE '\\'",
            (source_type, prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"),
        )
        conn.commit()


def delete_embedding_by_ref(
    source_type: str,
    ref_id: typing.Optional[int] = None,
    ref_key: typing.Optional[str] = None,
) -> None:
    conn = _get_conn()
    with _lock:
        if ref_id is not None:
            conn.execute(
                "DELETE FROM embeddings WHERE source_type = ? AND ref_id = ?",
                (source_type, ref_id),
            )
        elif ref_key is not None:
            conn.execute(
                "DELETE FROM embeddings WHERE source_type = ? AND ref_key = ?",
                (source_type, ref_key),
            )
        conn.commit()


# ------------------------------------------------------------------ home map (one floor plan)

def save_watch(watch_id: str, watch: typing.Dict) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute(
            "INSERT INTO watches (id, data) VALUES (?, ?)"
            " ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (watch_id, _json.dumps(watch)),
        )
        conn.commit()


def update_watch(watch_id: str, watch: typing.Dict) -> None:
    """Change a watch that is still there: one removed while it was being
    looked at must stay removed."""
    conn = _get_conn()
    with _lock:
        conn.execute("UPDATE watches SET data = ? WHERE id = ?", (_json.dumps(watch), watch_id))
        conn.commit()


def all_watch_rows() -> typing.List[typing.Dict]:
    conn = _get_conn()
    with _lock:
        rows = conn.execute("SELECT data FROM watches ORDER BY rowid").fetchall()
    return [_json.loads(row["data"]) for row in rows]


def delete_watch(watch_id: str) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
        conn.commit()


# ------------------------------------------------------------------ errands and what they ask

def _job_row(row: sqlite3.Row) -> typing.Dict[str, typing.Any]:
    """An errand or a question: its columns over what was saved as JSON."""
    found = _json.loads(row["data"])
    found.update({key: row[key] for key in row.keys() if key != "data"})
    return found


def _rows(table: str, where: str = "", values: typing.Sequence[typing.Any] = ()) -> typing.List[typing.Dict]:
    conn = _get_conn()
    with _lock:
        rows = conn.execute(f"SELECT * FROM {table} {where} ORDER BY id", tuple(values)).fetchall()
    return [_job_row(row) for row in rows]


def add_errand(status: str, data: typing.Dict) -> int:
    conn = _get_conn()
    with _lock:
        cursor = conn.execute(
            "INSERT INTO errands (status, ts, data) VALUES (?, ?, ?)",
            (status, datetime.now().isoformat(timespec="seconds"), _json.dumps(data)),
        )
        conn.commit()
        return int(cursor.lastrowid)


def get_errand(errand_id: int) -> typing.Optional[typing.Dict]:
    found = _rows("errands", "WHERE id = ?", (errand_id,))
    return found[0] if found else None


def errand_rows(statuses: typing.Sequence[str] = ()) -> typing.List[typing.Dict]:
    if not statuses:
        return _rows("errands")
    return _rows("errands", f"WHERE status IN ({','.join('?' * len(statuses))})", statuses)


def save_errand(errand: typing.Dict, only_if: typing.Sequence[str] = ()) -> bool:
    """Write an errand back, with the status it now has. only_if: just while the
    stored status is one of these, so a Stop made meanwhile is not undone.
    False when nothing was written."""
    data = {k: v for k, v in errand.items() if k not in ("id", "status", "ts")}
    where, values = "id = ?", [errand["id"]]
    if only_if:
        where += f" AND status IN ({','.join('?' * len(only_if))})"
        values += list(only_if)
    conn = _get_conn()
    with _lock:
        cursor = conn.execute(
            f"UPDATE errands SET status = ?, ts = ?, data = ? WHERE {where}",
            (errand["status"], datetime.now().isoformat(timespec="seconds"), _json.dumps(data), *values),
        )
        conn.commit()
        return cursor.rowcount > 0


def add_meeting(status: str, data: typing.Dict) -> int:
    conn = _get_conn()
    with _lock:
        cursor = conn.execute(
            "INSERT INTO meetings (status, ts, data) VALUES (?, ?, ?)",
            (status, datetime.now().isoformat(timespec="seconds"), _json.dumps(data)),
        )
        conn.commit()
        return int(cursor.lastrowid)


def get_meeting(meeting_id: int) -> typing.Optional[typing.Dict]:
    found = _rows("meetings", "WHERE id = ?", (meeting_id,))
    return found[0] if found else None


def meeting_rows(statuses: typing.Sequence[str] = ()) -> typing.List[typing.Dict]:
    if not statuses:
        return _rows("meetings")
    return _rows("meetings", f"WHERE status IN ({','.join('?' * len(statuses))})", statuses)


def save_meeting(meeting: typing.Dict) -> None:
    """Write back a meeting that is still there."""
    data = {k: v for k, v in meeting.items() if k not in ("id", "status", "ts")}
    conn = _get_conn()
    with _lock:
        conn.execute(
            "UPDATE meetings SET status = ?, ts = ?, data = ? WHERE id = ?",
            (meeting["status"], datetime.now().isoformat(timespec="seconds"), _json.dumps(data), meeting["id"]),
        )
        conn.commit()


def delete_meeting(meeting_id: int) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        conn.commit()


def add_approval(errand_id: int, data: typing.Dict) -> int:
    conn = _get_conn()
    with _lock:
        cursor = conn.execute(
            "INSERT INTO approvals (errand_id, status, ts, data) VALUES (?, 'pending', ?, ?)",
            (errand_id, datetime.now().isoformat(timespec="seconds"), _json.dumps(data)),
        )
        conn.commit()
        return int(cursor.lastrowid)


def get_approval(approval_id: int) -> typing.Optional[typing.Dict]:
    found = _rows("approvals", "WHERE id = ?", (approval_id,))
    return found[0] if found else None


def approval_rows(status: str = "") -> typing.List[typing.Dict]:
    return _rows("approvals", "WHERE status = ?", (status,)) if status else _rows("approvals")


def finish_approval(approval_id: int, result: str) -> None:
    """The allowed call ran: keep what it returned with the question."""
    approval = get_approval(approval_id)
    if approval is None:
        return
    data = {k: v for k, v in approval.items() if k not in ("id", "errand_id", "status", "ts")}
    data["result"] = result
    conn = _get_conn()
    with _lock:
        conn.execute(
            "UPDATE approvals SET status = 'done', data = ? WHERE id = ?", (_json.dumps(data), approval_id)
        )
        conn.commit()


def move_approval(approval_id: int, from_status: str, to_status: str) -> bool:
    """Change a question's status only from the one expected: two answers to the
    same question, or a restart, can never run its call twice."""
    conn = _get_conn()
    with _lock:
        cursor = conn.execute(
            "UPDATE approvals SET status = ? WHERE id = ? AND status = ?", (to_status, approval_id, from_status)
        )
        conn.commit()
        return cursor.rowcount > 0


def get_home_map() -> typing.Optional[typing.Dict[str, typing.Any]]:
    """The floor plan and its placements as stored, or None before an upload."""
    conn = _get_conn()
    with _lock:
        row = conn.execute(
            "SELECT image, mime, width, height, placements, updated FROM home_map WHERE id = 1"
        ).fetchone()
        return dict(row) if row else None


def save_home_map_image(image: bytes, mime: str, width: int, height: int) -> None:
    """Store the picture. A first upload starts with no placements; a
    replacement keeps the ones already there."""
    conn = _get_conn()
    with _lock:
        conn.execute(
            "INSERT INTO home_map (id, image, mime, width, height, placements, updated)"
            " VALUES (1, ?, ?, ?, ?, '[]', ?)"
            " ON CONFLICT(id) DO UPDATE SET image=excluded.image, mime=excluded.mime,"
            " width=excluded.width, height=excluded.height, updated=excluded.updated",
            (image, mime, width, height, datetime.now().timestamp()),
        )
        conn.commit()


def save_home_map_placements(placements: str) -> bool:
    """False when there is no map yet to put them on."""
    conn = _get_conn()
    with _lock:
        cursor = conn.execute("UPDATE home_map SET placements = ? WHERE id = 1", (placements,))
        conn.commit()
        return cursor.rowcount == 1


def delete_home_map() -> None:
    conn = _get_conn()
    with _lock:
        conn.execute("DELETE FROM home_map")
        conn.commit()


# ------------------------------------------------------------------

def wipe_all() -> None:
    """Delete every row the user owns: turns, facts, notes, routines, reminders, watches,
    errands, meetings and any sound kept of them, notifications, mcp servers, embeddings, the home map,
    and everything in kv except the remembered web port (not user data, and losing it would change the URL
    a bookmark points at for no reason connected to what Wipe is for).

    Resets a fresh session id, clears the in-memory conversation window, and
    reclaims the freed space with VACUUM — otherwise wony.db stays exactly
    as large after a wipe as it was the moment before.
    """
    from helpers.server_address import _PORT_KV_KEY

    global SESSION_ID
    conn = _get_conn()
    with _lock:
        try:
            conn.execute("DELETE FROM kv WHERE key != ?", (_PORT_KV_KEY,))
        except sqlite3.OperationalError:
            pass
        for table in ("turns", "facts", "notes", "routines", "reminders",
                      "notifications", "mcp_servers", "embeddings", "home_map", "watches",
                      "errands", "approvals", "meetings"):
            try:
                conn.execute(f"DELETE FROM {table}")
            except sqlite3.OperationalError:
                pass
        if _fts_available:
            try:
                conn.execute("INSERT INTO turns_fts(turns_fts) VALUES('delete-all')")
            except sqlite3.OperationalError:
                try:
                    conn.execute("DELETE FROM turns_fts")
                except sqlite3.OperationalError:
                    pass
        conn.commit()
        conn.execute("VACUUM")
        # The side log still holds what was deleted until it is emptied.
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        SESSION_ID = str(uuid.uuid4())[:12]

    # Sound kept of meetings (helpers/meetings.py audio_root).
    shutil.rmtree(os.path.splitext(_DB_FILE)[0] + "-meetings", ignore_errors=True)
    try:
        from helpers.conversation import Conversation
        Conversation.clear()
    except Exception:
        pass


def close() -> None:
    """Flush and close the SQLite connection. Safe to call multiple times."""
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.commit()
                _conn.close()
            except Exception:
                pass
            _conn = None


def _normalize_date(date_str: str) -> str:
    try:
        from helpers.timeutil import parse_when

        # History questions look back: "on Monday" means the one that passed.
        dt = parse_when(date_str, prefer="past")
        if dt:
            return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    return date_str[:10]
