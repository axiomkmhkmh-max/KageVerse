import json
from . import GameError
from ..combat import engine

class RewardService:
    """Claim-once reward box for bosses, wars and seasons (works for offline players)."""
    def __init__(self, g): self.g = g
    def add(self, cid, source, payload):
        self.g.db.run("INSERT INTO rewards_box(char_id,source,payload,created_at) VALUES(?,?,?,?)",
                      (cid, source, json.dumps(payload), self.g.now()))
    def pending(self, cid):
        rows = self.g.db.all("SELECT * FROM rewards_box WHERE char_id=? AND claimed=0 ORDER BY id", (cid,))
        for r in rows: r["payload"] = json.loads(r["payload"])
        return rows
    def count(self, cid):
        return self.g.db.one("SELECT COUNT(*) c FROM rewards_box WHERE char_id=? AND claimed=0", (cid,))["c"]
    def claim(self, cid, rid):
        with self.g.db.tx() as db:
            r = db.one("SELECT * FROM rewards_box WHERE id=? AND char_id=?", (rid, cid))
            if not r: raise GameError("reward_claimed")
            cur = db.run("UPDATE rewards_box SET claimed=1 WHERE id=? AND claimed=0", (rid,))
            if cur.rowcount != 1: raise GameError("reward_claimed")
            p = json.loads(r["payload"])
            res = self.g.economy.grant(cid, p.get("ryo", 0), p.get("xp", 0), p.get("items"), source="box:" + r["source"])
            self.g.log.write(cid, "claim_box", id=rid, source=r["source"])
            return res
    def claim_all(self, cid):
        tot = {"ryo": 0, "xp": 0, "items": {}, "n": 0}
        with self.g.db.tx():
            for r in self.pending(cid):
                res = self.claim(cid, r["id"])
                tot["ryo"] += res["ryo"]; tot["xp"] += res["xp"]; tot["n"] += 1
                for it, q in res["items"].items(): tot["items"][it] = tot["items"].get(it, 0) + q
        return tot

class RaidService:
    """World bosses (great beasts + legendary bosses): one shared HP pool, many players, individual fights.
    Anti-abuse: per-attempt damage cap, attempts per spawn, cooldown, minimum contribution for rewards."""
    def __init__(self, g): self.g = g
    @property
    def defs(self): return self.g.content.worldbosses
    def d(self, bid):
        d = self.defs.get(bid)
        if not d: raise GameError("unknown_enemy")
        return d
    def row(self, bid): return self.g.db.one("SELECT * FROM world_bosses WHERE boss_id=?", (bid,))

    # ---- lifecycle (lazy, evaluated on access) ------------------------------------------------
    def tick(self, bid):
        d = self.d(bid); rules = d["rules"]; now = self.g.now()
        with self.g.db.tx() as db:
            r = self.row(bid)
            if not r:
                ends = now + rules["window_min"] * 60 if d["kind"] == "legend" else None
                db.run("INSERT INTO world_bosses(boss_id,kind,status,hp,max_hp,cycle,spawn_at,ends_at) VALUES(?,?,?,?,?,?,?,?)",
                       (bid, d["kind"], "alive", d["stats"]["hp"], d["stats"]["hp"], 1, now, ends))
                return self.row(bid)
            if r["status"] == "alive" and r["ends_at"] and now >= r["ends_at"]:
                db.run("UPDATE world_bosses SET status='hidden',spawn_at=?,ends_at=NULL WHERE boss_id=?",
                       (r["ends_at"] + rules["interval_min"] * 60, bid)); r = self.row(bid)
            if r["status"] == "sealing" and now >= r["ends_at"]:
                db.run("UPDATE world_bosses SET status='hidden',spawn_at=?,ends_at=NULL WHERE boss_id=?",
                       (r["ends_at"] + rules["respawn_hours"] * 3600, bid)); r = self.row(bid)
            if r["status"] == "hidden" and now >= r["spawn_at"]:
                ends = now + rules["window_min"] * 60 if d["kind"] == "legend" else None
                db.run("UPDATE world_bosses SET status='alive',hp=max_hp,cycle=cycle+1,ends_at=?,spawn_at=? WHERE boss_id=?", (ends, now, bid))
                r = self.row(bid)
            return r

    def list(self, kind=None):
        out = []
        for bid, d in sorted(self.defs.items(), key=lambda kv: (kv[1]["level_req"], kv[0])):
            if kind and d["kind"] != kind: continue
            out.append((d, self.tick(bid)))
        return out

    def my_dmg(self, cid, bid, cycle):
        r = self.g.db.one("SELECT * FROM raid_dmg WHERE boss_id=? AND cycle=? AND char_id=?", (bid, cycle, cid))
        return r or {"dmg": 0, "attempts": 0}

    def top(self, bid, cycle, n=5):
        return self.g.db.all("SELECT c.name,r.dmg FROM raid_dmg r JOIN characters c ON c.id=r.char_id "
                             "WHERE r.boss_id=? AND r.cycle=? AND r.dmg>0 ORDER BY r.dmg DESC,r.char_id LIMIT ?", (bid, cycle, n))

    def eligible(self, cid, bid, cycle):
        d = self.d(bid)
        return self.my_dmg(cid, bid, cycle)["dmg"] >= d["stats"]["hp"] * d["rules"]["min_share"]

    def availability(self, cid, bid):
        d = self.d(bid); r = self.tick(bid); ch = self.g.chars.get(cid)
        if ch["level"] < d["level_req"]: return "level_too_low", {"level": d["level_req"]}
        if r["status"] != "alive": return "boss_not_alive", {}
        cd = self.g.db.one("SELECT until FROM cooldowns WHERE char_id=? AND key=?", (cid, "rd:" + bid))
        if cd and cd["until"] > self.g.now(): return "on_cooldown", {"secs": cd["until"] - self.g.now()}
        if self.my_dmg(cid, bid, r["cycle"])["attempts"] >= d["rules"]["attempts_per_cycle"]: return "no_attempts", {}
        return None, {}

    # ---- fighting -------------------------------------------------------------------------------
    def unit(self, d, r):
        return engine.make_unit("enemy", d["n"], 1, d["stats"], skills=json.loads(json.dumps(d["skills"])),
                                ai=d["ai"], enrage=d.get("enrage"), hp=r["hp"])

    def start(self, user_id, bid):
        g = self.g
        cid = g.chars.require_active(user_id)["id"]
        with g.db.tx() as db:
            ch = g.chars.refresh(cid)
            if g.combat.active(cid) or g.pvp.active(cid): raise GameError("already_in_battle")
            reason, p = self.availability(cid, bid)
            if reason: raise GameError(reason, **p)
            d = self.d(bid); r = self.row(bid)
            st = engine.new_state([g.combat.player_unit(ch), self.unit(d, r)], g.cfg["combat"], "player")
            st["raid"] = {"boss": bid, "cycle": r["cycle"], "start_hp": r["hp"]}
            db.run("INSERT OR IGNORE INTO raid_dmg(boss_id,cycle,char_id) VALUES(?,?,?)", (bid, r["cycle"], cid))
            db.run("UPDATE raid_dmg SET attempts=attempts+1 WHERE boss_id=? AND cycle=? AND char_id=?", (bid, r["cycle"], cid))
            cur = db.run("INSERT INTO battles(char_id,kind,enemy_id,state,status,started_at) VALUES(?,'raid',?,?,'active',?)",
                         (cid, bid, json.dumps(st), g.now()))
            g.log.write(cid, "raid_start", boss=bid, cycle=r["cycle"])
            return db.one("SELECT * FROM battles WHERE id=?", (cur.lastrowid,))

    def settle(self, b, st, outcome):
        """Applies the damage dealt in one fight to the shared pool (atomic, capped)."""
        g = self.g; cid = b["char_id"]; info = st["raid"]; bid = info["boss"]; d = self.d(bid); rules = d["rules"]
        dealt = max(0, info["start_hp"] - st["units"]["enemy"]["hp"])
        with g.db.tx() as db:
            r = self.row(bid)
            dealt = min(dealt, int(r["max_hp"] * rules["slice_cap_pct"]))
            applied, killed = 0, False
            if r["status"] == "alive" and r["cycle"] == info["cycle"] and dealt > 0:
                take = min(dealt, r["hp"])
                cur = db.run("UPDATE world_bosses SET hp=hp-? WHERE boss_id=? AND cycle=? AND status='alive' AND hp>=?",
                             (take, bid, r["cycle"], take))
                if cur.rowcount == 1:
                    applied = take
                    db.run("UPDATE raid_dmg SET dmg=dmg+?,last_hit=? WHERE boss_id=? AND cycle=? AND char_id=?",
                           (applied, g.now(), bid, r["cycle"], cid))
                    if r["hp"] - applied <= 0: killed = self._kill(bid, r["cycle"])
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,?,?)", (cid, "rd:" + bid, g.now() + rules["cooldown_min"] * 60))
            g.log.write(cid, "raid_hit", boss=bid, dealt=applied, killed=killed)
            return {"boss": bid, "dealt": applied, "killed": killed, "hp": self.row(bid)["hp"]}

    def _kill(self, bid, cycle):
        g = self.g; d = self.d(bid); rules = d["rules"]; now = g.now(); db = g.db
        if d["kind"] == "beast":
            cur = db.run("UPDATE world_bosses SET status='sealing',ends_at=? WHERE boss_id=? AND cycle=? AND status='alive' AND hp=0",
                         (now + rules["seal_window_min"] * 60, bid, cycle))
        else:
            cur = db.run("UPDATE world_bosses SET status='hidden',spawn_at=?,ends_at=NULL WHERE boss_id=? AND cycle=? AND status='alive' AND hp=0",
                         (now + rules["interval_min"] * 60, bid, cycle))
        if cur.rowcount != 1: return False        # someone else already finished it
        self._distribute(bid, cycle)
        g.log.write(None, "boss_kill", boss=bid, cycle=cycle)
        return True

    def _distribute(self, bid, cycle):
        g = self.g; d = self.d(bid); rules = d["rules"]; rng = g.rng
        rows = g.db.all("SELECT * FROM raid_dmg WHERE boss_id=? AND cycle=? AND dmg>0 ORDER BY dmg DESC,char_id", (bid, cycle))
        max_hp = d["stats"]["hp"]; need = max_hp * rules["min_share"]
        for i, r in enumerate(rows):
            if r["dmg"] < need: continue            # ineffective participation earns nothing
            w = 0.5 + 0.5 * min(1.0, r["dmg"] / (max_hp * rules["full_share"]))
            items = {}
            for _ in range(2 if i == 0 else 1):    # top contributor gets a second roll
                for dr in d["drops"]:
                    if rng.random() < dr["chance"] * w:
                        items[dr["item"]] = items.get(dr["item"], 0) + rng.randint(dr["min"], dr["max"])
            ryo = int(rng.randint(*d["reward"]["ryo"]) * w)
            g.rewards.add(r["char_id"], "boss:" + bid, {"ryo": ryo, "xp": int(d["reward"]["xp"] * w), "items": items, "boss": bid})
