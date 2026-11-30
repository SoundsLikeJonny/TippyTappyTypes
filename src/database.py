#      TippyTappyTypes is a minimal typing test software that sits in the corner of your screen while you work!
#      Copyright (C) 2026 Jon Evans
#
#      This program is free software: you can redistribute it and/or modify
#      it under the terms of the GNU General Public License as published by
#      the Free Software Foundation, either version 3 of the License, or
#      (at your option) any later version.
#
#      This program is distributed in the hope that it will be useful,
#      but WITHOUT ANY WARRANTY; without even the implied warranty of
#      MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#      GNU General Public License for more details.
#
#      You should have received a copy of the GNU General Public License
#      along with this program.  If not, see <https://www.gnu.org/licenses/>.


from typing import List, Dict, Any, Optional, Tuple
import sqlite3
import json
import os
import queue
import threading
from datetime import datetime


def _user_data_dir() -> str:
    """Return the per-user data directory: %APPDATA%\\TippyTappyTypes on Windows."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "TippyTappyTypes")


_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS tests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT,
        timestamp TEXT,
        wpm REAL,
        accuracy REAL,
        mistakes TEXT,
        duration REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS character_stats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT,
        character TEXT,
        errors INTEGER,
        total_typed INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ngram_stats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT,
        ngram TEXT,
        errors INTEGER,
        total_typed INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS personal_bests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT,
        pr_key TEXT,
        wpm REAL,
        accuracy REAL,
        timestamp TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_personal_bests_key
    ON personal_bests (user_email, pr_key)
    """,
)


class Database:
    """Manages SQLite database for user progress and statistics.

    All writes are dispatched to a background thread via a queue so that
    the UI thread (and therefore typing) is never blocked by disk I/O.
    """

    _STOP = object()  # sentinel that shuts the writer thread down

    def __init__(self, db_path: str = "") -> None:
        if not db_path:
            db_path = os.path.join(_user_data_dir(), "typing.db")
        self.db_path: str = db_path
        self._migrate_legacy()
        self._init_db()

        self._write_queue: queue.Queue = queue.Queue()
        self._writer_thread = threading.Thread(
            target=self._writer_loop, daemon=True, name="db-writer"
        )
        self._writer_thread.start()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _migrate_legacy(self) -> None:
        """Copy database from old data/ directory if the new location is empty."""
        if os.path.exists(self.db_path):
            return
        legacy = os.path.join("data", "typing.db")
        if os.path.exists(legacy):
            import shutil
            os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
            shutil.copy2(legacy, self.db_path)

    def _init_db(self) -> None:
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = self._open_conn()
        try:
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Background writer
    # ------------------------------------------------------------------

    def _open_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _writer_loop(self) -> None:
        """Runs on the background thread; drains the write queue serially."""
        conn = self._open_conn()
        while True:
            item = self._write_queue.get()
            if item is self._STOP:
                conn.close()
                break
            op, args = item
            try:
                self._dispatch(conn, op, args)
            except Exception:
                pass  # never crash the writer thread
            finally:
                self._write_queue.task_done()

    def _dispatch(self, conn: sqlite3.Connection, op: str, args: tuple) -> None:
        """Run one queued write operation on the writer thread's connection."""
        handlers = {
            "save_test": self._do_save_test,
            "update_char_stats": self._do_update_char_stats,
            "update_ngram_stats": self._do_update_ngram_stats,
            "save_personal_best": self._do_save_personal_best,
        }
        handlers[op](conn, *args)

    def _do_save_test(
        self,
        conn: sqlite3.Connection,
        user_email: Optional[str],
        wpm: float,
        accuracy: float,
        mistakes: Dict[str, int],
        duration: float,
    ) -> None:
        conn.execute(
            """INSERT INTO tests (user_email, timestamp, wpm, accuracy, mistakes, duration)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_email, datetime.now().isoformat(), wpm, accuracy,
             json.dumps(mistakes), duration),
        )
        conn.commit()

    def _do_update_char_stats(
        self,
        conn: sqlite3.Connection,
        user_email: Optional[str],
        char: str,
        is_error: bool,
    ) -> None:
        row = conn.execute(
            """SELECT id, errors, total_typed FROM character_stats
               WHERE user_email IS ? AND character = ?""",
            (user_email, char),
        ).fetchone()
        self._upsert_char_stat(conn, row, user_email, char, is_error)
        conn.commit()

    @staticmethod
    def _upsert_char_stat(conn, row, user_email, char, is_error) -> None:
        """Update an existing character row, or insert a new one."""
        if row:
            conn.execute(
                """UPDATE character_stats SET errors = ?, total_typed = ? WHERE id = ?""",
                (row[1] + (1 if is_error else 0), row[2] + 1, row[0]),
            )
            return
        conn.execute(
            """INSERT INTO character_stats (user_email, character, errors, total_typed)
               VALUES (?, ?, ?, ?)""",
            (user_email, char, 1 if is_error else 0, 1),
        )

    def _do_update_ngram_stats(
        self,
        conn: sqlite3.Connection,
        user_email: Optional[str],
        ngram_errors: Dict[str, int],
        ngram_total: Dict[str, int],
    ) -> None:
        for ngram, total in ngram_total.items():
            errors = ngram_errors.get(ngram, 0)
            self._upsert_ngram_stat(conn, user_email, ngram, errors, total)
        conn.commit()

    @staticmethod
    def _upsert_ngram_stat(conn, user_email, ngram, errors, total) -> None:
        """Update an existing n-gram row, or insert a new one."""
        row = conn.execute(
            "SELECT id, errors, total_typed FROM ngram_stats "
            "WHERE user_email IS ? AND ngram = ?", (user_email, ngram)
        ).fetchone()
        if row:
            conn.execute(
                """UPDATE ngram_stats SET errors = ?, total_typed = ? WHERE id = ?""",
                (row[1] + errors, row[2] + total, row[0]),
            )
            return
        conn.execute(
            """INSERT INTO ngram_stats (user_email, ngram, errors, total_typed)
               VALUES (?, ?, ?, ?)""",
            (user_email, ngram, errors, total),
        )

    def _do_save_personal_best(
        self,
        conn: sqlite3.Connection,
        user_email: Optional[str],
        pr_key: str,
        wpm: float,
        accuracy: float,
    ) -> None:
        row = conn.execute(
            """SELECT id, wpm FROM personal_bests
               WHERE user_email IS ? AND pr_key = ?""",
            (user_email, pr_key),
        ).fetchone()
        self._upsert_personal_best(conn, row, user_email, pr_key, wpm, accuracy)
        conn.commit()

    @staticmethod
    def _upsert_personal_best(conn, row, user_email, pr_key, wpm, accuracy) -> None:
        """Update a stored best when beaten, or insert the first one."""
        if row:
            if wpm > row[1]:
                conn.execute(
                    """UPDATE personal_bests SET wpm = ?, accuracy = ?, timestamp = ?
                       WHERE id = ?""",
                    (wpm, accuracy, datetime.now().isoformat(), row[0]),
                )
            return
        conn.execute(
            """INSERT INTO personal_bests (user_email, pr_key, wpm, accuracy, timestamp)
               VALUES (?, ?, ?, ?, ?)""",
            (user_email, pr_key, wpm, accuracy, datetime.now().isoformat()),
        )

    # ------------------------------------------------------------------
    # Public write API  (UI thread — non-blocking)
    # ------------------------------------------------------------------

    def save_test(
        self,
        user_email: Optional[str],
        wpm: float,
        accuracy: float,
        mistakes: Dict[str, int],
        duration: float,
    ) -> None:
        self._write_queue.put(("save_test", (user_email, wpm, accuracy, mistakes, duration)))

    def save_personal_best(
        self,
        user_email: Optional[str],
        pr_key: str,
        wpm: float,
        accuracy: float,
    ) -> None:
        self._write_queue.put(
            ("save_personal_best", (user_email, pr_key, wpm, accuracy))
        )

    def update_char_stats(
        self,
        user_email: Optional[str],
        char: str,
        is_error: bool,
    ) -> None:
        self._write_queue.put(("update_char_stats", (user_email, char, is_error)))

    def update_ngram_stats(
        self,
        user_email: Optional[str],
        ngram_errors: Dict[str, int],
        ngram_total: Dict[str, int],
    ) -> None:
        self._write_queue.put(
            ("update_ngram_stats", (user_email, ngram_errors, ngram_total))
        )

    # ------------------------------------------------------------------
    # Public read API  (UI thread — uses a short-lived read connection)
    # ------------------------------------------------------------------

    def get_stats(self, user_email: Optional[str]) -> Dict[str, Any]:
        conn = self._open_conn()
        try:
            row, chars = self._query_stats(conn, user_email)
        finally:
            conn.close()
        return {
            "avg_wpm": row[0] or 0.0,
            "avg_accuracy": row[1] or 0.0,
            "total_tests": row[2],
            "problem_chars": chars,
        }

    @staticmethod
    def _query_stats(conn, user_email):
        """Return the aggregate test row and the top problem characters."""
        if user_email is None:
            where, params = "user_email IS NULL", ()
        else:
            where, params = "user_email = ?", (user_email,)
        row = conn.execute(
            f"SELECT AVG(wpm), AVG(accuracy), COUNT(*) FROM tests WHERE {where}",
            params,
        ).fetchone()
        chars = conn.execute(
            f"""SELECT character, errors, total_typed FROM character_stats
                WHERE {where} ORDER BY errors DESC LIMIT 10""",
            params,
        ).fetchall()
        return row, chars

    def get_ngram_stats(self, user_email: Optional[str]) -> Dict[str, Any]:
        conn = self._open_conn()
        try:
            ngrams = self._query_ngrams(conn, user_email)
        finally:
            conn.close()
        return {"problem_ngrams": ngrams}

    @staticmethod
    def _query_ngrams(conn, user_email):
        """Return the user's top problem n-grams."""
        if user_email is None:
            where, params = "user_email IS NULL", ()
        else:
            where, params = "user_email = ?", (user_email,)
        return conn.execute(
            f"""SELECT ngram, errors, total_typed FROM ngram_stats
                WHERE {where} ORDER BY errors DESC LIMIT 30""",
            params,
        ).fetchall()

    def get_personal_bests(self, user_email: Optional[str]) -> Dict[str, float]:
        """Return every stored personal best for the user, keyed by pr_key."""
        conn = self._open_conn()
        try:
            if user_email is None:
                rows = conn.execute(
                    "SELECT pr_key, wpm FROM personal_bests WHERE user_email IS NULL"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT pr_key, wpm FROM personal_bests WHERE user_email = ?",
                    (user_email,),
                ).fetchall()
        finally:
            conn.close()

        return {row[0]: row[1] for row in rows}

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Flush pending writes and stop the background thread cleanly."""
        self._write_queue.put(self._STOP)
        self._writer_thread.join(timeout=5)
