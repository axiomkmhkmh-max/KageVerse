import json
from . import GameError
from ..combat import engine
from ..combat.engine import CombatError

class SeasonService:
    """Competitive seasons. One rating system serves duels, wars and Kage eligibility."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.social["pvp"]

    def current(self):
        g = self.g; now = g.now()
        with g.db.tx() as db:
            s = db.one("SELECT * FROM seasons WHERE status='active' ORDER BY id DESC LIMIT 1")
            if s and now >= s["end_ts"]:
                self._close(s); s = None
            if not s:
                cur = db.run("INSERT INTO seasons(start_ts,end_ts,status) VALUES(?,?,'active')", (now, now + self.cfg["season_days"] * 86400))
                s = db.one("SELECT * FROM seasons WHERE id=?", (cur.lastrowid,))
            return s

    def _close(self, s):
        g = self.g; c = self.cfg
        top = max(t["top"] for t in c["tiers"])
        rows = g.db.all("SELECT char_id,rating FROM pvp_rating WHERE season_id=? AND wins+losses+draws>=? ORDER BY rating DESC,wins DESC,char_id LIMIT ?",
                        (s["id"], c["min_matches"], top))
        for rank, r in enumerate(rows, 1):
            tier = next((t for t in c["tiers"] if rank <= t["top"]), None)
            if tier:
                g.rewards.add(r["char_id"], "season:%d" % s["id"], {"ryo": tier["ryo"], "xp": tier["xp"], "items": tier["items"], "rank": rank})
        g.db.run("UPDATE seasons SET status='closed' WHERE id=?", (s["id"],))
        g.log.write(None, "season_close", season=s["id"])

    def ensure(self, cid, sid):
        db = self.g.db; c = self.cfg
        r = db.one("SELECT * FROM pvp_rating WHERE char_id=? AND season_id=?", (cid, sid))
        if r: return r
        prev = db.one("SELECT rating FROM pvp_rating WHERE char_id=? AND season_id<? ORDER BY season_id DESC LIMIT 1", (cid, sid))
        start = c["start_rating"]
        rating = start if not prev else int(start + (prev["rating"] - start) * c["reset_keep"])   # soft reset between seasons
        db.run("INSERT OR IGNORE INTO pvp_rating(char_id,season_id,rating) VALUES(?,?,?)", (cid, sid, rating))
        return db.one("SELECT * FROM pvp_rating WHERE char_id=? AND season_id=?", (cid, sid))

    def ranking(self, limit=10, offset=0):
        s = self.current()
        return self.g.db.all("SELECT c.name,r.rating,r.wins,r.losses,r.draws FROM pvp_rating r JOIN characters c ON c.id=r.char_id "
                             "WHERE r.season_id=? ORDER BY r.rating DESC,r.wins DESC,r.char_id LIMIT ? OFFSET ?", (s["id"], limit, offset))

    def position(self, cid):
        s = self.current(); r = self.ensure(cid, s["id"])
        return self.g.db.one("SELECT COUNT(*)+1 p FROM pvp_rating WHERE season_id=? AND (rating>? OR (rating=? AND wins>?))",
                             (s["id"], r["rating"], r["rating"], r["wins"]))["p"]

class PvpService:
    """Player-vs-player duels, war duels and treason duels. Simultaneous-turn rounds with a deadline."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.social["pvp"]

    def rating(self, cid):
        s = self.g.seasons.current()
        return self.g.seasons.ensure(cid, s["id"])["rating"]

    def active(self, cid):
        return self.g.db.one("SELECT * FROM pvp_battles WHERE status='active' AND (a_id=? OR b_id=?)", (cid, cid))
    def busy(self, cid): return bool(self.g.combat.active(cid) or self.active(cid))

    # ---- challenges --------------------------------------------------------------------------
    def challenge(self, cid, name):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            t = db.one("SELECT * FROM characters WHERE name=? AND active=1", (" ".join(name.split()),))
            if not t: raise GameError("player_not_found")
            if t["id"] == cid: raise GameError("bad_target")
            for x in (ch, t):
                if x["level"] < c["min_level"]: raise GameError("pvp_level", level=c["min_level"])
            if g.gov.law_blocks_pvp(ch, t): raise GameError("law_no_inner_pvp")
            if self.busy(cid): raise GameError("already_in_battle")
            now = g.now()
            n = db.one("SELECT COUNT(*) c FROM pvp_challenges WHERE from_id=? AND status='pending' AND expires_at>?", (cid, now))["c"]
            if n >= c["max_pending"]: raise GameError("too_many_challenges")
            if db.one("SELECT 1 x FROM pvp_challenges WHERE from_id=? AND to_id=? AND status='pending' AND expires_at>?", (cid, t["id"], now)):
                raise GameError("challenge_exists")
            cur = db.run("INSERT INTO pvp_challenges(from_id,to_id,status,created_at,expires_at) VALUES(?,?,'pending',?,?)", (cid, t["id"], now, now + c["challenge_expire_s"]))
            return {"id": cur.lastrowid, "to_user": t["user_id"], "to_id": t["id"], "to_name": t["name"]}

    def inbox(self, cid):
        return self.g.db.all("SELECT p.id,c.name,c.level FROM pvp_challenges p JOIN characters c ON c.id=p.from_id "
                             "WHERE p.to_id=? AND p.status='pending' AND p.expires_at>? ORDER BY p.id DESC LIMIT 8", (cid, self.g.now()))

    def accept(self, cid, chal_id):
        g = self.g
        with g.db.tx() as db:
            c = db.one("SELECT * FROM pvp_challenges WHERE id=?", (chal_id,))
            if not c or c["to_id"] != cid or c["status"] != "pending": raise GameError("challenge_gone")
            if g.now() > c["expires_at"]: raise GameError("challenge_expired")
            if g.gov.law_blocks_pvp(g.chars.get(cid), g.chars.get(c["from_id"])): raise GameError("law_no_inner_pvp")
            b = self._create(c["from_id"], cid, "duel", None)
            db.run("UPDATE pvp_challenges SET status='accepted' WHERE id=?", (chal_id,))
            return b

    def decline(self, cid, chal_id):
        cur = self.g.db.run("UPDATE pvp_challenges SET status='declined' WHERE id=? AND to_id=? AND status='pending'", (chal_id, cid))
        if cur.rowcount != 1: raise GameError("challenge_gone")
        return self.g.db.one("SELECT * FROM pvp_challenges WHERE id=?", (chal_id,))

    def direct(self, a_id, b_id, kind, ref):
        """Battle without acceptance (war attacks, treason duels). Busy targets cannot be attacked."""
        return self._create(a_id, b_id, kind, ref)

    def _create(self, a_id, b_id, kind, ref):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            if self.busy(a_id) or self.busy(b_id): raise GameError("opponent_busy")
            a = g.chars.get(a_id); b = g.chars.get(b_id)
            da, dbb = g.chars.derive(a), g.chars.derive(b)
            ua = g.combat.player_unit(a, hp=da["hp"], chakra=da["chakra"], uid="a", team=0)
            ub = g.combat.player_unit(b, hp=dbb["hp"], chakra=dbb["chakra"], uid="b", team=1)
            st = engine.new_state([ua, ub], dict(g.cfg["combat"], skill_power_cap=c["skill_power_cap"]), "a", 0)
            st["pvp"] = True; st["afk"] = {"a": 0, "b": 0}
            season = g.seasons.current()
            cur = db.run("INSERT INTO pvp_battles(a_id,b_id,kind,ref_id,state,status,turn,pending,deadline,season_id,started_at) "
                         "VALUES(?,?,?,?,?,'active',0,'{}',?,?,?)",
                         (a_id, b_id, kind, ref, json.dumps(st), g.now() + c["turn_secs"], season["id"], g.now()))
            g.log.write(a_id, "pvp_start", opponent=b_id, kind=kind, battle=cur.lastrowid)
            return db.one("SELECT * FROM pvp_battles WHERE id=?", (cur.lastrowid,))

    # ---- rounds ------------------------------------------------------------------------------
    def for_user(self, user_id, bid):
        ch = self.g.chars.by_user(user_id)
        b = self.g.db.one("SELECT * FROM pvp_battles WHERE id=?", (bid,))
        if not ch or not b or ch["id"] not in (b["a_id"], b["b_id"]): raise GameError("battle_not_found")
        return b

    def fresh(self, user_id, bid):
        """Loads a battle, first resolving it if its round deadline has passed."""
        b = self.for_user(user_id, bid)
        if b["status"] == "active" and b["deadline"] <= self.g.now():
            self._timeout(b["id"]); b = self.for_user(user_id, bid)
        return b

    def state(self, b): return json.loads(b["state"])
    def pending(self, b): return json.loads(b["pending"])
    def me(self, b, cid): return "a" if b["a_id"] == cid else "b"

    def act(self, user_id, bid, turn, action):
        g = self.g
        with g.db.tx() as db:
            b = self.fresh(user_id, bid); cid = g.chars.by_user(user_id)["id"]
            if b["status"] != "active": raise GameError("battle_over")
            if b["turn"] != turn: raise GameError("stale_button")
            me = self.me(b, cid); st = self.state(b); pend = self.pending(b)
            if action["type"] == "flee": return self._finish(b, st, [], forfeit=me)
            if action["type"] == "item": raise GameError("pvp_no_items")
            if me in pend: raise GameError("already_acted")
            try: engine.validate(st, me, action)
            except CombatError as e: raise GameError(e.code, **e.params)
            pend[me] = action
            if len(pend) == 2: return self._resolve(b, st, pend)
            db.run("UPDATE pvp_battles SET pending=? WHERE id=? AND status='active'", (json.dumps(pend), b["id"]))
            return {"finished": False, "waiting": True, "events": [], "battle_id": b["id"], "turn": b["turn"]}

    def _resolve(self, b, st, pend):
        g = self.g; c = self.cfg
        for u in ("a", "b"): st["afk"][u] = 0 if u in pend else st["afk"][u] + 1
        ev = engine.step(st, pend, g.rng)
        lim = c["afk_limit"]; afk = [u for u in ("a", "b") if st["afk"][u] >= lim]
        if st["status"] != "active": return self._finish(b, st, ev)
        if afk: return self._finish(b, st, ev, forfeit="both" if len(afk) == 2 else afk[0])
        g.db.run("UPDATE pvp_battles SET state=?,turn=turn+1,pending='{}',deadline=? WHERE id=? AND status='active'",
                 (json.dumps(st), g.now() + c["turn_secs"], b["id"]))
        return {"finished": False, "waiting": False, "events": ev, "battle_id": b["id"], "turn": b["turn"] + 1}

    def _timeout(self, bid):
        with self.g.db.tx() as db:
            b = db.one("SELECT * FROM pvp_battles WHERE id=? AND status='active' AND deadline<=?", (bid, self.g.now()))
            if not b: return None
            return self._resolve(b, self.state(b), self.pending(b))

    def sweep(self):
        """Resolves every overdue round (called by the bot's background job). Returns [(battle_id, result)]."""
        out = []
        for b in self.g.db.all("SELECT id FROM pvp_battles WHERE status='active' AND deadline<=?", (self.g.now(),)):
            try: r = self._timeout(b["id"])
            except GameError: continue
            if r: out.append((b["id"], r))
        return out

    def _finish(self, b, st, ev, forfeit=None):
        g = self.g
        with g.db.tx() as db:
            a_id, b_id = b["a_id"], b["b_id"]
            if forfeit == "both": winner = None
            elif forfeit: winner = b_id if forfeit == "a" else a_id
            else: winner = a_id if st["status"] == "won" else b_id if st["status"] == "lost" else None
            cur = db.run("UPDATE pvp_battles SET status='done',winner=?,state=?,ended_at=? WHERE id=? AND status='active'", (winner, json.dumps(st), g.now(), b["id"]))
            if cur.rowcount != 1: raise GameError("battle_over")
            delta = self._rate(b, winner)
            if b["kind"] == "war":
                if winner: g.wars.record(b["ref_id"], winner, a_id if winner == b_id else b_id)
                else: g.wars.record_draw(b["ref_id"], a_id, b_id)
            elif b["kind"] == "treason":
                g.gov.treason_result(a_id, b_id, won=(winner == a_id))
            db.run("UPDATE pvp_battles SET delta=? WHERE id=?", (json.dumps(delta), b["id"]))
            g.log.write(a_id, "pvp_end", battle=b["id"], winner=winner, kind=b["kind"])
            return {"finished": True, "waiting": False, "winner": winner, "events": ev, "battle_id": b["id"], "delta": delta,
                    "forfeit": forfeit, "turn": b["turn"]}

    def _rate(self, b, winner):
        """Elo-style rating with anti-farming: per-pair and per-day caps (capped matches are unrated)."""
        if b["kind"] not in ("duel", "war"): return None
        g = self.g; c = self.cfg; db = g.db; a_id, b_id = b["a_id"], b["b_id"]; day = g.day()
        ra = g.seasons.ensure(a_id, b["season_id"]); rb = g.seasons.ensure(b_id, b["season_id"])
        def cnt(cid, key):
            r = db.one("SELECT n FROM counters WHERE char_id=? AND key=? AND day=?", (cid, key, day)); return r["n"] if r else 0
        def inc(cid, key): db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,?,?,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, key, day))
        lo, hi = min(a_id, b_id), max(a_id, b_id)
        rated = cnt(lo, "pvp:%d" % hi) < c["pair_daily"] and cnt(a_id, "pvr") < c["daily_rated"] and cnt(b_id, "pvr") < c["daily_rated"]
        inc(lo, "pvp:%d" % hi)
        d = 0
        if rated:
            inc(a_id, "pvr"); inc(b_id, "pvr")
            sa = 1.0 if winner == a_id else 0.0 if winner == b_id else 0.5
            exp = 1.0 / (1.0 + 10 ** ((rb["rating"] - ra["rating"]) / 400.0))
            d = int(round(c["k"] * (sa - exp)))
        w_a = 1 if winner == a_id else 0; l_a = 1 if winner == b_id else 0; dr = 1 if winner is None else 0
        db.run("UPDATE pvp_rating SET rating=MAX(0,rating+?),wins=wins+?,losses=losses+?,draws=draws+? WHERE char_id=? AND season_id=?", (d, w_a, l_a, dr, a_id, b_id and b["season_id"]))
        db.run("UPDATE pvp_rating SET rating=MAX(0,rating-?),wins=wins+?,losses=losses+?,draws=draws+? WHERE char_id=? AND season_id=?", (d, l_a, w_a, dr, b_id, b["season_id"]))
        if rated and winner and cnt(winner, "pvx") < c["daily_rewards"]:
            inc(winner, "pvx"); g.economy.grant(winner, c["win"]["ryo"], c["win"]["xp"], source="pvp")
        return {"a": d, "b": -d, "rated": rated}

    def history(self, cid, limit=8, offset=0):
        rows = self.g.db.all("SELECT p.*,ca.name an,cb.name bn FROM pvp_battles p JOIN characters ca ON ca.id=p.a_id JOIN characters cb ON cb.id=p.b_id "
                             "WHERE p.status='done' AND (p.a_id=? OR p.b_id=?) ORDER BY p.id DESC LIMIT ? OFFSET ?", (cid, cid, limit, offset))
        for r in rows: r["delta"] = json.loads(r["delta"]) if r["delta"] else None
        return rows
