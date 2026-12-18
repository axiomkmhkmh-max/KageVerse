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

# Phase 2 (power systems) + phase 3 (social / competitive). Additive only: phase-1 data is preserved.
SCHEMA_V2 = """
ALTER TABLE characters ADD COLUMN rogue INTEGER NOT NULL DEFAULT 0;
ALTER TABLE characters ADD COLUMN traitor INTEGER NOT NULL DEFAULT 0;
ALTER TABLE characters ADD COLUMN rogue_ts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE characters ADD COLUMN strikes INTEGER NOT NULL DEFAULT 0;
ALTER TABLE characters ADD COLUMN band_id INTEGER;

-- hereditary eye progression
CREATE TABLE char_eye(char_id INTEGER PRIMARY KEY REFERENCES characters(id), stage INTEGER NOT NULL DEFAULT 0,
  pattern TEXT, updated_at INTEGER NOT NULL);
-- great beast hosts: one beast per character, one host per beast
CREATE TABLE char_beast(char_id INTEGER PRIMARY KEY REFERENCES characters(id), beast_id TEXT NOT NULL,
  stage INTEGER NOT NULL DEFAULT 0, mastery INTEGER NOT NULL DEFAULT 0, sealed_at INTEGER NOT NULL);
CREATE UNIQUE INDEX ux_beast_host ON char_beast(beast_id);
-- world bosses (great beasts + legendary bosses): shared HP pool
CREATE TABLE world_bosses(boss_id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, hp INTEGER NOT NULL,
  max_hp INTEGER NOT NULL, cycle INTEGER NOT NULL DEFAULT 0, spawn_at INTEGER NOT NULL, ends_at INTEGER);
CREATE TABLE raid_dmg(boss_id TEXT NOT NULL, cycle INTEGER NOT NULL, char_id INTEGER NOT NULL,
  dmg INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, last_hit INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(boss_id,cycle,char_id));
-- one claim-once reward box for bosses, wars, seasons
CREATE TABLE rewards_box(id INTEGER PRIMARY KEY AUTOINCREMENT, char_id INTEGER NOT NULL, source TEXT NOT NULL,
  payload TEXT NOT NULL, created_at INTEGER NOT NULL, claimed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX ix_box_char ON rewards_box(char_id,claimed);

-- PvP
CREATE TABLE seasons(id INTEGER PRIMARY KEY AUTOINCREMENT, start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL,
  status TEXT NOT NULL);
CREATE TABLE pvp_rating(char_id INTEGER NOT NULL, season_id INTEGER NOT NULL, rating INTEGER NOT NULL,
  wins INTEGER NOT NULL DEFAULT 0, losses INTEGER NOT NULL DEFAULT 0, draws INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(char_id,season_id));
CREATE TABLE pvp_challenges(id INTEGER PRIMARY KEY AUTOINCREMENT, from_id INTEGER NOT NULL, to_id INTEGER NOT NULL,
  status TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL);
CREATE TABLE pvp_battles(id INTEGER PRIMARY KEY AUTOINCREMENT, a_id INTEGER NOT NULL, b_id INTEGER NOT NULL,
  kind TEXT NOT NULL, ref_id INTEGER, state TEXT NOT NULL, status TEXT NOT NULL, turn INTEGER NOT NULL DEFAULT 0,
  pending TEXT NOT NULL DEFAULT '{}', deadline INTEGER NOT NULL, season_id INTEGER, winner INTEGER,
  delta TEXT, started_at INTEGER NOT NULL, ended_at INTEGER);
CREATE INDEX ix_pvp_active ON pvp_battles(status,deadline);

-- village government
CREATE TABLE village_state(village_id TEXT PRIMARY KEY, treasury INTEGER NOT NULL DEFAULT 0 CHECK(treasury>=0),
  kage_id INTEGER, term_end INTEGER, laws TEXT NOT NULL DEFAULT '[]');
CREATE TABLE village_roles(char_id INTEGER PRIMARY KEY, village_id TEXT NOT NULL, role TEXT NOT NULL, since INTEGER NOT NULL);
CREATE TABLE elections(id INTEGER PRIMARY KEY AUTOINCREMENT, village_id TEXT NOT NULL, status TEXT NOT NULL,
  start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, winner_id INTEGER);
CREATE TABLE candidates(election_id INTEGER NOT NULL, char_id INTEGER NOT NULL, PRIMARY KEY(election_id,char_id));
CREATE TABLE votes(election_id INTEGER NOT NULL, voter_id INTEGER NOT NULL, cand_id INTEGER NOT NULL,
  PRIMARY KEY(election_id,voter_id));
CREATE TABLE village_missions(id INTEGER PRIMARY KEY AUTOINCREMENT, village_id TEXT NOT NULL, type_id TEXT NOT NULL,
  ryo INTEGER NOT NULL, xp INTEGER NOT NULL, slots INTEGER NOT NULL, taken INTEGER NOT NULL DEFAULT 0,
  level_req INTEGER NOT NULL DEFAULT 1, duration_min INTEGER NOT NULL, created_by INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL);
CREATE TABLE village_mission_runs(mission_id INTEGER NOT NULL, char_id INTEGER NOT NULL, ready_at INTEGER NOT NULL,
  claimed INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(mission_id,char_id));

-- wars (village vs village, band vs village)
CREATE TABLE wars(id INTEGER PRIMARY KEY AUTOINCREMENT, att_type TEXT NOT NULL, att_id TEXT NOT NULL, def_id TEXT NOT NULL,
  status TEXT NOT NULL, declared_at INTEGER NOT NULL, start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL,
  att_score INTEGER NOT NULL DEFAULT 0, def_score INTEGER NOT NULL DEFAULT 0, winner TEXT, declared_by INTEGER,
  stake INTEGER NOT NULL DEFAULT 0);
CREATE TABLE war_members(war_id INTEGER NOT NULL, char_id INTEGER NOT NULL, side TEXT NOT NULL,
  fights INTEGER NOT NULL DEFAULT 0, points INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(war_id,char_id));

-- outlaw bands
CREATE TABLE bands(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE, leader_id INTEGER NOT NULL,
  treasury INTEGER NOT NULL DEFAULT 0 CHECK(treasury>=0), points INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'active');
CREATE TABLE band_invites(band_id INTEGER NOT NULL, char_id INTEGER NOT NULL, created_at INTEGER NOT NULL,
  PRIMARY KEY(band_id,char_id));
"""

# Phase 4 (endgame): heartwood fruit, ripple/rinne eyes, tenfold colossus. Additive only.
SCHEMA_V3 = """
-- fruit consumption is capped per character and logged (anti-abuse + audit)
CREATE TABLE char_fruit(char_id INTEGER PRIMARY KEY REFERENCES characters(id), eaten INTEGER NOT NULL DEFAULT 0,
  last_ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE fruit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, char_id INTEGER NOT NULL, ts INTEGER NOT NULL);
-- unlocked endgame eyes (ripple / rinne)
CREATE TABLE char_endgame(char_id INTEGER PRIMARY KEY REFERENCES characters(id), ripple INTEGER NOT NULL DEFAULT 0,
  rinne INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL);
-- the tenfold colossus: a single world-wide host slot (separate from the regular beast path)
CREATE TABLE char_tenfold(char_id INTEGER PRIMARY KEY REFERENCES characters(id), stage INTEGER NOT NULL DEFAULT 0,
  mastery INTEGER NOT NULL DEFAULT 0, sealed_at INTEGER NOT NULL, slot TEXT NOT NULL DEFAULT 'tenfold');
CREATE UNIQUE INDEX ux_tenfold_host ON char_tenfold(slot);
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
        v = self.conn.execute("SELECT v FROM schema_version").fetchone()[0]
        if v < 2:
            self.conn.executescript(SCHEMA_V2)
            self.conn.execute("UPDATE schema_version SET v=2"); v = 2
        if v < 3:
            self.conn.executescript(SCHEMA_V3)
            self.conn.execute("UPDATE schema_version SET v=3")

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
