import sqlite3, threading
from contextlib import contextmanager

SCHEMA_V1 = """
CREATE TABLE users(user_id INTEGER PRIMARY KEY, username TEXT, lang TEXT NOT NULL DEFAULT 'fa',
  state TEXT, state_data TEXT, is_banned INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);
CREATE TABLE characters(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL UNIQUE REFERENCES users(user_id),
  name TEXT NOT NULL COLLATE NOCASE UNIQUE, race_id TEXT, village_id TEXT,
  race_rolled INTEGER NOT NULL DEFAULT 0, village_rolled INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 0,
  level INTEGER NOT NULL DEFAULT 1, xp INTEGER NOT NULL DEFAULT 0, age_base INTEGER NOT NULL, born_ts INTEGER NOT NULL,
  hp INTEGER NOT NULL DEFAULT 1 CHECK(hp>=0), chakra INTEGER NOT NULL DEFAULT 0 CHECK(chakra>=0),
  ryo INTEGER NOT NULL DEFAULT 0 CHECK(ryo>=0), regen_ts INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE inventory(id INTEGER PRIMARY KEY AUTOINCREMENT, char_id INTEGER NOT NULL REFERENCES characters(id),
  item_id TEXT NOT NULL, qty INTEGER NOT NULL CHECK(qty>=0), upgrade INTEGER NOT NULL DEFAULT 0,
  equipped INTEGER NOT NULL DEFAULT 0, stack INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX ux_inv_stack ON inventory(char_id,item_id) WHERE stack=1;
CREATE TABLE char_jutsu(char_id INTEGER NOT NULL REFERENCES characters(id), jutsu_id TEXT NOT NULL,
  learned_at INTEGER NOT NULL, PRIMARY KEY(char_id,jutsu_id));
CREATE TABLE battles(id INTEGER PRIMARY KEY AUTOINCREMENT, char_id INTEGER NOT NULL REFERENCES characters(id),
  kind TEXT NOT NULL, enemy_id TEXT NOT NULL, state TEXT NOT NULL, status TEXT NOT NULL, turn INTEGER NOT NULL DEFAULT 0,
  started_at INTEGER NOT NULL, ended_at INTEGER);
CREATE UNIQUE INDEX ux_battle_active ON battles(char_id) WHERE status='active';
CREATE TABLE cooldowns(char_id INTEGER NOT NULL, key TEXT NOT NULL, until INTEGER NOT NULL, PRIMARY KEY(char_id,key));
CREATE TABLE counters(char_id INTEGER NOT NULL, key TEXT NOT NULL, day INTEGER NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(char_id,key,day));
CREATE TABLE missions_state(char_id INTEGER NOT NULL, mission_id TEXT NOT NULL, status TEXT NOT NULL,
  started_at INTEGER, ready_at INTEGER, completed INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(char_id,mission_id));
CREATE TABLE logs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, char_id INTEGER, action TEXT NOT NULL, detail TEXT);
CREATE TABLE schema_version(v INTEGER NOT NULL);
"""

class Database:
    def __init__(self, path=":memory:"):
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.RLock()
        self._depth = 0
        self._migrate()

    def _migrate(self):
        has = self.conn.execute("SELECT name FROM sqlite_master WHERE name='schema_version'").fetchone()
        if not has:
            self.conn.executescript(SCHEMA_V1)
            self.conn.execute("INSERT INTO schema_version VALUES(1)")

    @contextmanager
    def tx(self):
        """Re-entrant IMMEDIATE transaction: all sensitive operations run inside one."""
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self
                finally:
                    self._depth -= 1
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield self
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            finally:
                self._depth = 0

    def run(self, sql, args=()):
        with self._lock:
            return self.conn.execute(sql, args)

    def one(self, sql, args=()):
        r = self.run(sql, args).fetchone()
        return dict(r) if r else None

    def all(self, sql, args=()):
        return [dict(r) for r in self.run(sql, args).fetchall()]
