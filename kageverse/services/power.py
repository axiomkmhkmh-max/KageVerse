from . import GameError
from .character import CharacterService

class CharacterService23(CharacterService):
    """Phase 2/3 aware derived stats: rogues lose village perks; eye and beast bonuses are applied here only."""
    def derive(self, ch):
        base = dict(ch, village_id=None) if ch.get("rogue") else ch
        out = super().derive(base)
        eb = self.g.eyes.bonuses(ch["id"]); bb = self.g.beasts.bonuses(ch["id"])
        out["atk"] = int(round(out["atk"] * eb["atk_mult"] * bb["atk_mult"]))
        out["hp"] = int(round(out["hp"] * bb["hp_mult"]))
        out["chakra"] = int(round(out["chakra"] * bb["chakra_mult"]))
        out["crit"] = min(self.g.content.eyes.get("crit_cap", 0.4), out["crit"] + eb["crit"])
        out["dodge_bonus"] = out["dodge_bonus"] + eb["dodge"] + bb["dodge"]
        out["regen_mult"] = out["regen_mult"] * bb["regen_mult"]
        return out

class EyeService:
    """Hereditary eye (Cinder Eye line). Stage = number of completed stages."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.eyes

    def row(self, cid): return self.g.db.one("SELECT * FROM char_eye WHERE char_id=?", (cid,))
    def stage(self, cid):
        r = self.row(cid)
        return (r["stage"], r["pattern"]) if r else (0, None)
    def eligible(self, ch): return ch["race_id"] == self.cfg.get("race")
    def next_def(self, cid):
        st, _ = self.stage(cid); S = self.cfg["stages"]
        return S[st] if st < len(S) else None

    def unmet(self, cid, pattern=None):
        d = self.next_def(cid)
        if not d: return [("eye_max", {})]
        out = self.g.req.unmet(cid, d["req"])
        if d.get("needs_pattern"):
            pt = self.cfg["patterns"].get(pattern)
            if not pt: out.append(("need_pattern", {}))
            else: out += self.g.req.unmet(cid, pt["req"])
        return out

    def advance(self, cid, pattern=None):
        g = self.g
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if not self.eligible(ch): raise GameError("eye_clan_only")
            if g.combat.active(cid) or g.pvp.active(cid): raise GameError("already_in_battle")
            st, pat = self.stage(cid); d = self.next_def(cid)
            u = self.unmet(cid, pattern)
            if u: raise GameError(u[0][0], **u[0][1])
            g.req.consume(cid, d["req"], "eye")
            if d.get("needs_pattern"):
                g.req.consume(cid, self.cfg["patterns"][pattern]["req"], "eye_pattern"); pat = pattern
            db.run("INSERT INTO char_eye(char_id,stage,pattern,updated_at) VALUES(?,?,?,?) ON CONFLICT(char_id) DO UPDATE SET "
                   "stage=excluded.stage,pattern=excluded.pattern,updated_at=excluded.updated_at", (cid, st + 1, pat, g.now()))
            g.log.write(cid, "eye_advance", stage=d["id"], pattern=pat)
            return d

    def bonuses(self, cid):
        out = {"crit": 0.0, "dodge": 0.0, "atk_mult": 1.0}
        st, pat = self.stage(cid)
        if not st: return out
        for d in self.cfg["stages"][:st]:
            b = d.get("bonus", {})
            out["crit"] += b.get("crit", 0); out["dodge"] += b.get("dodge", 0); out["atk_mult"] *= b.get("atk_mult", 1.0)
        return out

    def abilities(self, cid):
        st, pat = self.stage(cid); ids = []
        for d in self.cfg["stages"][:st]: ids += d.get("abilities", [])
        if pat: ids += self.cfg["patterns"][pat]["abilities"]
        return ids

    def eternal(self, cid):
        st, _ = self.stage(cid)
        return any(d.get("eternal") for d in self.cfg["stages"][:st])

class BeastService:
    """Great Beast hosting (jinchuriki-style). One beast per host, one host per beast."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.beast_cfg

    def host(self, cid): return self.g.db.one("SELECT * FROM char_beast WHERE char_id=?", (cid,))
    def lock_secs(self, cid):
        r = self.g.db.one("SELECT until FROM cooldowns WHERE char_id=? AND key='beast_lock'", (cid,))
        return max(0, r["until"] - self.g.now()) if r else 0

    def bonuses(self, cid):
        out = {"atk_mult": 1.0, "hp_mult": 1.0, "chakra_mult": 1.0, "regen_mult": 1.0, "dodge": 0.0}
        h = self.host(cid)
        if not h: return out
        for d in self.cfg["stages"][:h["stage"] + 1]:
            for k, v in d.get("bonus", {}).items():
                if k == "dodge": out[k] += v
                else: out[k] *= v
        return out

    def abilities(self, cid):
        h = self.host(cid)
        if not h: return []
        return ["bs_%s_%d" % (h["beast_id"], i) for i in self.cfg["stages"][h["stage"]]["skills"]]

    def seal(self, cid, bid):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if bid not in g.content.beasts: raise GameError("unknown_enemy")
            if self.host(cid): raise GameError("beast_already")
            if self.lock_secs(cid) > 0: raise GameError("beast_locked", secs=self.lock_secs(cid))
            wb = g.raids.tick(bid)
            if wb["status"] != "sealing": raise GameError("seal_closed")
            if not g.raids.eligible(cid, bid, wb["cycle"]): raise GameError("seal_not_eligible")
            key = "sl:%s:%d" % (bid, wb["cycle"])
            used = db.one("SELECT n FROM counters WHERE char_id=? AND key=? AND day=0", (cid, key))
            if used and used["n"] >= c["seal"]["max_tries"]: raise GameError("seal_no_tries")
            g.inventory.remove(cid, "binding_seal", 1)       # consumed even on failure; rolled back if the seal race is lost
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,?,0,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, key))
            s = c["seal"]; lvl_req = g.content.worldbosses[bid]["level_req"]
            chance = max(s["min"], min(s["max"], s["base"] + s["per_level"] * (ch["level"] - lvl_req)))
            if g.rng.random() >= chance:
                g.log.write(cid, "seal_fail", beast=bid)
                return {"success": False, "chance": chance}
            cur = db.run("UPDATE world_bosses SET status='hosted',ends_at=NULL WHERE boss_id=? AND status='sealing'", (bid,))
            if cur.rowcount != 1: raise GameError("seal_closed")
            db.run("INSERT INTO char_beast(char_id,beast_id,stage,mastery,sealed_at) VALUES(?,?,0,0,?)", (cid, bid, g.now()))
            g.log.write(cid, "seal_beast", beast=bid)
            return {"success": True, "chance": chance}

    def extract(self, cid):
        g = self.g
        with g.db.tx() as db:
            h = self.host(cid)
            if not h: raise GameError("no_beast")
            if g.combat.active(cid) or g.pvp.active(cid): raise GameError("already_in_battle")
            g.inventory.remove(cid, "extraction_scroll", 1)
            db.run("DELETE FROM char_beast WHERE char_id=?", (cid,))
            lock = self.cfg["extract_lock_hours"] * 3600
            until = g.now() + lock
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,'beast_lock',?)", (cid, until))
            # the freed beast cannot be obtained by anyone before the same lock expires
            db.run("UPDATE world_bosses SET status='hidden',spawn_at=?,ends_at=NULL WHERE boss_id=? AND status='hosted'", (until, h["beast_id"]))
            g.log.write(cid, "extract_beast", beast=h["beast_id"])
            return h

    def train(self, cid):
        g = self.g; t = self.cfg["train"]
        with g.db.tx() as db:
            h = self.host(cid)
            if not h: raise GameError("no_beast")
            cd = db.one("SELECT until FROM cooldowns WHERE char_id=? AND key='beast_train'", (cid,))
            if cd and cd["until"] > g.now(): raise GameError("on_cooldown", secs=cd["until"] - g.now())
            r = db.one("SELECT n FROM counters WHERE char_id=? AND key='bt' AND day=?", (cid, g.day()))
            if r and r["n"] >= t["daily"]: raise GameError("no_attempts")
            g.economy.spend(cid, t["ryo"], "beast_train")
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,'bt',?,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, g.day()))
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,'beast_train',?)", (cid, g.now() + t["cooldown_min"] * 60))
            db.run("UPDATE char_beast SET mastery=MIN(100,mastery+?) WHERE char_id=?", (t["gain"], cid))
            return t["gain"]

    def on_battle(self, cid):
        """Mastery from real use in battle, with a daily cap."""
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            if not self.host(cid): return 0
            r = db.one("SELECT n FROM counters WHERE char_id=? AND key='bm' AND day=?", (cid, g.day()))
            used = r["n"] if r else 0
            gain = min(c["battle_gain"], max(0, c["battle_daily_cap"] - used))
            if gain <= 0: return 0
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,'bm',?,?) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+excluded.n", (cid, g.day(), gain))
            db.run("UPDATE char_beast SET mastery=MIN(100,mastery+?) WHERE char_id=?", (gain, cid))
            return gain

    def stage_req(self, cid):
        """(stage_def, requirement dict, mastery needed) for the next stage, or None."""
        h = self.host(cid)
        if not h: return None
        S = self.cfg["stages"]; nxt = h["stage"] + 1
        if nxt >= len(S): return None
        d = S[nxt]; req = dict(d["req"])
        req["level"] = self.g.content.worldbosses[h["beast_id"]]["level_req"] + d.get("level_offset", 0)
        items = dict(req.get("items", {}))
        if "core" in items: items["core_" + h["beast_id"]] = items.pop("core")
        req["items"] = items
        mastery = req.pop("mastery", 0)
        return d, req, mastery

    def upgrade(self, cid):
        g = self.g
        with g.db.tx() as db:
            sr = self.stage_req(cid)
            if sr is None:
                raise GameError("no_beast" if not self.host(cid) else "beast_max")
            d, req, mastery = sr; h = self.host(cid)
            if h["mastery"] < mastery: raise GameError("need_mastery", need=mastery)
            g.req.check(cid, req); g.req.consume(cid, req, "beast_stage")
            cur = db.run("UPDATE char_beast SET stage=stage+1 WHERE char_id=? AND stage=?", (cid, h["stage"]))
            if cur.rowcount != 1: raise GameError("battle_over")
            g.log.write(cid, "beast_stage", beast=h["beast_id"], stage=d["id"])
            return d
