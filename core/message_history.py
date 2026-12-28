"""Local message history stored in SQLite (no network, no cloud).

Every sent or received message is stored together with its direction
(``sent`` / ``received``), the physical mode (``sound`` / ``light``), a status
and a UTC timestamp.  Connections are only ever opened to a local file.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from .paths import history_path


@dataclass
class HistoryRecord:
    """One stored message."""

    id: int
    timestamp: str      # ISO-8601 UTC string
    direction: str      # "sent" | "received"
    mode: str           # "sound" | "light"
    text: str
    nbytes: int
    status: str         # "ok" | "error" | "cancelled"
    detail: str = ""

    def local_time(self) -> datetime:
        """Return the timestamp converted to the computer's local timezone."""
        try:
            return datetime.fromisoformat(self.timestamp).astimezone()
        except ValueError:
            return datetime.now()

    def pretty_time(self) -> str:
        return self.local_time().strftime("%d %b %Y  %H:%M:%S")

    def short_time(self) -> str:
        dt = self.local_time()
        now = datetime.now().astimezone()
        if dt.date() == now.date():
            return dt.strftime("Today %H:%M")
        return dt.strftime("%d %b %H:%M")


class MessageHistory:
    """Thread-safe SQLite message store."""

    SCHEMA = """
        CREATE TABLE IF NOT EXISTS messages (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            ts        TEXT    NOT NULL,
            direction TEXT    NOT NULL,
            mode      TEXT    NOT NULL,
            text      TEXT    NOT NULL,
            nbytes    INTEGER NOT NULL,
            status    TEXT    NOT NULL DEFAULT 'ok',
            detail    TEXT    NOT NULL DEFAULT ''
        );
    """

    def __init__(self, path: Optional[Path | str] = None, max_entries: int = 500):
        self.path = Path(path) if path is not None else history_path()
        self.max_entries = max(10, int(max_entries))
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(self.SCHEMA)
            self._conn.commit()

    # ----------------------------------------------------------------- write
    def add(
        self,
        direction: str,
        mode: str,
        text: str,
        *,
        status: str = "ok",
        detail: str = "",
        timestamp: Optional[str] = None,
    ) -> int:
        """Store a message and return its row id."""
        ts = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
        nbytes = len(text.encode("utf-8", errors="replace"))
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (ts, direction, mode, text, nbytes, status, detail) VALUES (?,?,?,?,?,?,?)",
                (ts, direction, mode, text, nbytes, status, detail),
            )
            self._conn.commit()
            row_id = int(cur.lastrowid)
            # Trim the oldest entries beyond max_entries.
            self._conn.execute(
                "DELETE FROM messages WHERE id NOT IN (SELECT id FROM messages ORDER BY id DESC LIMIT ?)",
                (self.max_entries,),
            )
            self._conn.commit()
            return row_id

    def delete(self, record_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM messages WHERE id = ?", (int(record_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages")
            self._conn.commit()

    # ------------------------------------------------------------------ read
    def list(
        self,
        limit: Optional[int] = None,
        mode: Optional[str] = None,
        direction: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[HistoryRecord]:
        """Return newest-first records, optionally filtered."""
        clauses: List[str] = []
        params: List[object] = []
        if mode in ("sound", "light"):
            clauses.append("mode = ?")
            params.append(mode)
        if direction in ("sent", "received"):
            clauses.append("direction = ?")
            params.append(direction)
        if search:
            clauses.append("text LIKE ? ESCAPE '\\'")
            escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.append(f"%{escaped}%")
        sql = "SELECT * FROM messages"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_record(row) for row in rows]

    def recent(self, limit: int = 4) -> List[HistoryRecord]:
        return self.list(limit=limit)

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])

    def get(self, record_id: int) -> Optional[HistoryRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM messages WHERE id = ?", (int(record_id),)).fetchone()
        return self._row_to_record(row) if row is not None else None

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> HistoryRecord:
        return HistoryRecord(
            id=int(row["id"]),
            timestamp=row["ts"],
            direction=row["direction"],
            mode=row["mode"],
            text=row["text"],
            nbytes=int(row["nbytes"]),
            status=row["status"],
            detail=row["detail"] or "",
        )
