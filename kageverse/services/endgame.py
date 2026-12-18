import math
from . import GameError
from .character import CharacterService
from .battle import CombatService
from .pvp import PvpService, SeasonService
from .raid import RaidService
from ..combat import engine

def dr(x, c):
    """Diminishing returns for stacked positive bonuses (scale c); negative values pass through unchanged."""
    return c * (1.0 - math.exp(-x / c)) if x > 0 else x

def classify(u):
    """Build tag used by the counter-build system: burst / control / tank / sustain."""
    sk = list(u["skills"].values())
    et = lambda s: (s.get("effect") or {}).get("type")
    foe = lambda s: (s.get("effect") or {}).get("target") != "self"
    score = {
        "control": sum(1 for s in sk if et(s) in ("stun", "silence", "slow", "weaken") and foe(s)),
        "burst": sum(1 for s in sk if s.get("power", 0) >= 140) + (1 if u["atk"] >= 1.5 * u["def"] else 0),
        "tank": sum(1 for s in sk if et(s) in ("shield", "counter", "absorb")) + (1 if u["def"] >= 0.8 * u["atk"] else 0),
        "sustain": sum(1 for s in sk if et(s) in ("cleanse", "haste") or s.get("drain")),
    }
    best = max(score.values())
    if best == 0: return "burst"
    return next(t for t in ("burst", "control", "tank", "sustain") if score[t] == best)

def balance_pair(ua, ub, bal):
    """PvP normalisation: stats are pulled toward the pair's mean so gear/race gaps shrink (never vanish), then builds are
    tagged and each build gets a small bonus against the build it counters."""
    k = bal["compress"]
    for stat in ("atk", "def", "spd", "max_hp"):
        m = (ua[stat] + ub[stat]) / 2.0
        for u in (ua, ub):
            new = m + (u[stat] - m) * k
            if stat == "max_hp":
                ratio = u["hp"] / u["max_hp"] if u["max_hp"] else 1.0
                u["max_hp"] = max(1, int(round(new))); u["hp"] = max(1, int(round(u["max_hp"] * ratio)))
            else:
                u[stat] = float(new)
    for u in (ua, ub): u["build"] = classify(u)
    for u in (ua, ub):
        beats = bal["counters"].get(u["build"])
        if beats: u["vs"] = {beats: bal["counter_mult"]}

class CharacterService4(CharacterService):
    """Final derived stats: eye / beast / endgame / gear bonuses are combined with diminishing returns,
    and element + school resistances (negative = weakness) are exposed to combat."""
    def derive(self, ch):
        g = self.g; cid = ch["id"]
        base = dict(ch, village_id=None) if ch.get("rogue") else ch
        out = CharacterService.derive(self, base)
        B = g.content.endgame.get("balance", {"dr": {"crit": 0.12, "dodge": 0.10, "mult": 0.30}, "resist_cap": 0.5})
        eb = g.eyes.bonuses(cid); bb = g.beasts.bonuses(cid); xb = g.endgame.bonuses(cid)
        extra = (eb["atk_mult"] - 1.0) + (bb["atk_mult"] - 1.0) + xb["atk_mult"]
        out["atk"] = int(round(out["atk"] * (1.0 + dr(extra, B["dr"]["mult"]))))
        out["hp"] = int(round(out["hp"] * bb["hp_mult"] * (1.0 + xb["hp_mult"])))
        out["chakra"] = int(round(out["chakra"] * bb["chakra_mult"] * (1.0 + xb["chakra_mult"])))
        out["crit"] = min(g.content.eyes.get("crit_cap", 0.4), out["crit"] + dr(eb["crit"] + xb["crit"], B["dr"]["crit"]))
        out["dodge_bonus"] = out["dodge_bonus"] + dr(eb["dodge"] + bb["dodge"] + xb["dodge"], B["dr"]["dodge"])
        out["regen_mult"] = max(0.2, out["regen_mult"] * bb["regen_mult"] * (1.0 + xb["regen_mult"]))
        cap = B["resist_cap"]
        out["resist"] = {k: max(-cap, min(cap, v)) for k, v in xb["resist"].items()}
        out["school_resist"] = {k: max(-cap, min(cap, v)) for k, v in xb["school_resist"].items()}
        return out

class EndgameService:
    """Heartwood fruit, Ripple Eye, Ripple-Cinder Eye, ability limits, endgame crafting. Skyborn-only paths."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.endgame

    # ---- fruit -----------------------------------------------------------------------------------
    def fruit_count(self, cid):
        r = self.g.db.one("SELECT eaten FROM char_fruit WHERE char_id=?", (cid,))
        return r["eaten"] if r else 0

    def eat_fruit(self, cid):
        g = self.g; f = self.cfg["fruit"]
        with g.db.tx() as db:
            if g.combat.active(cid) or g.pvp.active(cid): raise GameError("already_in_battle")
            n = self.fruit_count(cid)
            if n >= f["max"]: raise GameError("fruit_limit", max=f["max"])
            r = db.one("SELECT last_ts FROM char_fruit WHERE char_id=?", (cid,))
            wait = (r["last_ts"] + f["cooldown_days"] * 86400 - g.now()) if r else 0
            if wait > 0: raise GameError("on_cooldown", secs=wait)
            g.inventory.remove(cid, f["item"], 1)
            db.run("INSERT INTO char_fruit(char_id,eaten,last_ts) VALUES(?,1,?) ON CONFLICT(char_id) DO UPDATE SET eaten=eaten+1,last_ts=excluded.last_ts", (cid, g.now()))
            db.run("INSERT INTO fruit_log(char_id,ts) VALUES(?,?)", (cid, g.now()))
            g.log.write(cid, "eat_fruit", n=n + 1)
            c = g.chars.get(cid); g.chars.set_vitals(cid, c["hp"], c["chakra"])
            return n + 1

    # ---- ripple / rinne ---------------------------------------------------------------------------
    def has(self, cid, key):
        if key not in ("ripple", "rinne"): return False
        r = self.g.db.one("SELECT %s v FROM char_endgame WHERE char_id=?" % key, (cid,))
        return bool(r and r["v"])

    def unlock(self, cid, key):
        g = self.g
        if key not in ("ripple", "rinne"): raise GameError("unknown_recipe")
        c = self.cfg[key]
        with g.db.tx() as db:
            if g.combat.active(cid) or g.pvp.active(cid): raise GameError("already_in_battle")
            if self.has(cid, key): raise GameError("endgame_done")
            g.req.check(cid, c["req"]); g.req.consume(cid, c["req"], "endgame_" + key)
            db.run("INSERT INTO char_endgame(char_id,%s,updated_at) VALUES(?,1,?) ON CONFLICT(char_id) DO UPDATE SET %s=1,updated_at=excluded.updated_at" % (key, key), (cid, g.now()))
            g.log.write(cid, "endgame_unlock", key=key)

    def unmet(self, cid, key): return self.g.req.unmet(cid, self.cfg[key]["req"])

    # ---- aggregated bonuses / abilities ---------------------------------------------------------------
    def bonuses(self, cid):
        g = self.g
        out = {"crit": 0.0, "dodge": 0.0, "atk_mult": 0.0, "hp_mult": 0.0, "chakra_mult": 0.0, "regen_mult": 0.0, "resist": {}, "school_resist": {}}
        if not self.cfg: return out
        def add(b, times=1):
            for k in ("crit", "dodge", "atk_mult", "hp_mult", "chakra_mult", "regen_mult"): out[k] += b.get(k, 0) * times
            for k in ("resist", "school_resist"):
                for el, v in b.get(k, {}).items(): out[k][el] = out[k].get(el, 0) + v * times
        n = self.fruit_count(cid)
        if n: add(self.cfg["fruit"]["per_fruit"], n)
        for key in ("ripple", "rinne"):
            if self.has(cid, key): add(self.cfg[key]["bonus"])
        h = g.tenfold.host(cid)
        if h: add(g.tenfold.stage_def(h["stage"]).get("bonus", {}))
        for it in g.inventory.equipped(cid):
            p = g.content.items[it["item_id"]].get("passive")
            if p: add(p)
        return out

    def abilities(self, cid):
        ids = []
        if not self.cfg: return ids
        for key in ("ripple", "rinne"):
            if self.has(cid, key): ids += self.cfg[key]["abilities"]
        ids += self.g.tenfold.abilities(cid)
        return ids

    def exhausted(self, cid, aid):
        lim = self.g.content.abilities[aid].get("daily")
        if not lim: return False
        r = self.g.db.one("SELECT n FROM counters WHERE char_id=? AND key=? AND day=?", (cid, "ab:" + aid, self.g.day()))
        return bool(r and r["n"] >= lim)

    def charge(self, cid, used):
        """Daily-limited abilities are charged once per battle in which they were used."""
        for sid, n in (used or {}).items():
            a = self.g.content.abilities.get(sid)
            if a and a.get("daily") and n > 0:
                self.g.db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,?,?,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, "ab:" + sid, self.g.day()))

    # ---- crafting ------------------------------------------------------------------------------------
    def recipes(self): return self.cfg.get("recipes", [])
    def craft(self, cid, rid):
        g = self.g
        r = next((x for x in self.recipes() if x["id"] == rid), None)
        if not r: raise GameError("unknown_recipe")
        with g.db.tx():
            g.req.check(cid, r["req"]); g.req.consume(cid, r["req"], "craft")
            for it, q in r["out"].items(): g.inventory.add(cid, it, q)
            g.log.write(cid, "craft", recipe=rid)
            return r

class TenfoldService:
    """The Tenfold Colossus: one host in the whole world, Skyborn with a Ripple Eye only, separate from the regular beast path."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.endgame["tenfold"]
    @property
    def boss_id(self): return self.g.content.endgame["boss"]["id"]

    def host(self, cid): return self.g.db.one("SELECT * FROM char_tenfold WHERE char_id=?", (cid,))
    def holder(self): return self.g.db.one("SELECT * FROM char_tenfold LIMIT 1")
    def stage_def(self, i): return self.cfg["stages"][i]
    def lock_secs(self, cid):
        r = self.g.db.one("SELECT until FROM cooldowns WHERE char_id=? AND key='tenfold_lock'", (cid,))
        return max(0, r["until"] - self.g.now()) if r else 0
    def abilities(self, cid):
        if not self.g.content.endgame: return []
        h = self.host(cid)
        return list(self.stage_def(h["stage"])["skills"]) if h else []

    def seal(self, cid):
        g = self.g; c = self.cfg; s = c["seal"]
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if ch["race_id"] != g.content.endgame["race"]: raise GameError("need_race")
            if not g.endgame.has(cid, "ripple"): raise GameError("need_ripple")
            if self.host(cid): raise GameError("tenfold_already")
            if self.lock_secs(cid) > 0: raise GameError("beast_locked", secs=self.lock_secs(cid))
            bid = self.boss_id; wb = g.raids.tick(bid)
            if wb["status"] != "sealing": raise GameError("seal_closed")
            if not g.raids.eligible(cid, bid, wb["cycle"]): raise GameError("seal_not_eligible")
            key = "sl:%s:%d" % (bid, wb["cycle"])
            used = db.one("SELECT n FROM counters WHERE char_id=? AND key=? AND day=0", (cid, key))
            if used and used["n"] >= s["max_tries"]: raise GameError("seal_no_tries")
            g.inventory.remove(cid, s["item"], 1)
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,?,0,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, key))
            lvl = g.content.worldbosses[bid]["level_req"]
            chance = max(s["min"], min(s["max"], s["base"] + s["per_level"] * (ch["level"] - lvl)))
            if g.rng.random() >= chance:
                g.log.write(cid, "tenfold_seal_fail"); return {"success": False, "chance": chance}
            cur = db.run("UPDATE world_bosses SET status='hosted',ends_at=NULL WHERE boss_id=? AND status='sealing'", (bid,))
            if cur.rowcount != 1: raise GameError("seal_closed")
            db.run("INSERT INTO char_tenfold(char_id,stage,mastery,sealed_at) VALUES(?,0,0,?)", (cid, g.now()))
            g.log.write(cid, "tenfold_seal")
            return {"success": True, "chance": chance}

    def extract(self, cid):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            h = self.host(cid)
            if not h: raise GameError("no_beast")
            if g.combat.active(cid) or g.pvp.active(cid): raise GameError("already_in_battle")
            g.inventory.remove(cid, c["extract_item"], 1)
            db.run("DELETE FROM char_tenfold WHERE char_id=?", (cid,))
            until = g.now() + c["extract_lock_hours"] * 3600
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,'tenfold_lock',?)", (cid, until))
            db.run("UPDATE world_bosses SET status='hidden',spawn_at=?,ends_at=NULL WHERE boss_id=? AND status='hosted'", (until, self.boss_id))
            g.log.write(cid, "tenfold_extract")

    def train(self, cid):
        g = self.g; t = self.cfg["train"]
        with g.db.tx() as db:
            if not self.host(cid): raise GameError("no_beast")
            cd = db.one("SELECT until FROM cooldowns WHERE char_id=? AND key='tenfold_train'", (cid,))
            if cd and cd["until"] > g.now(): raise GameError("on_cooldown", secs=cd["until"] - g.now())
            r = db.one("SELECT n FROM counters WHERE char_id=? AND key='tt' AND day=?", (cid, g.day()))
            if r and r["n"] >= t["daily"]: raise GameError("no_attempts")
            g.economy.spend(cid, t["ryo"], "tenfold_train")
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,'tt',?,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, g.day()))
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,'tenfold_train',?)", (cid, g.now() + t["cooldown_min"] * 60))
            db.run("UPDATE char_tenfold SET mastery=MIN(100,mastery+?) WHERE char_id=?", (t["gain"], cid))
            return t["gain"]

    def on_battle(self, cid):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            if not self.host(cid): return 0
            r = db.one("SELECT n FROM counters WHERE char_id=? AND key='tm' AND day=?", (cid, g.day()))
            gain = min(c["battle_gain"], max(0, c["battle_daily_cap"] - (r["n"] if r else 0)))
            if gain <= 0: return 0
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,'tm',?,?) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+excluded.n", (cid, g.day(), gain))
            db.run("UPDATE char_tenfold SET mastery=MIN(100,mastery+?) WHERE char_id=?", (gain, cid))
            return gain

    def stage_req(self, cid):
        h = self.host(cid)
        if not h: return None
        S = self.cfg["stages"]; nxt = h["stage"] + 1
        if nxt >= len(S): return None
        d = S[nxt]; req = dict(d["req"])
        req["level"] = self.g.content.worldbosses[self.boss_id]["level_req"] + d.get("level_offset", 0)
        mastery = req.pop("mastery", 0)
        return d, req, mastery

    def upgrade(self, cid):
        g = self.g
        with g.db.tx() as db:
            sr = self.stage_req(cid)
            if sr is None: raise GameError("no_beast" if not self.host(cid) else "beast_max")
            d, req, mastery = sr; h = self.host(cid)
            if h["mastery"] < mastery: raise GameError("need_mastery", need=mastery)
            g.req.check(cid, req); g.req.consume(cid, req, "tenfold_stage")
            cur = db.run("UPDATE char_tenfold SET stage=stage+1 WHERE char_id=? AND stage=?", (cid, h["stage"]))
            if cur.rowcount != 1: raise GameError("battle_over")
            g.log.write(cid, "tenfold_stage", stage=d["id"])
            return d

class CombatService4(CombatService):
    """Adds endgame abilities, resistances and daily ability limits to every unit built for PvE / raids / PvP."""
    def player_unit(self, ch, hp=None, chakra=None, uid="player", team=0):
        g = self.g; cid = ch["id"]; d = g.chars.derive(ch)
        skills = {}
        for jid in g.jutsu.learned(cid):
            j = g.content.jutsu[jid]
            skills[jid] = {"n": j["n"], "power": j["power"], "cost": j["cost"], "cd": j["cd"], "element": j["element"], "effect": j["effect"]}
        eternal = g.eyes.eternal(cid)
        for aid in g.eyes.abilities(cid) + g.beasts.abilities(cid) + g.endgame.abilities(cid):
            a = g.content.abilities[aid]
            if g.endgame.exhausted(cid, aid): continue                       # daily limit reached: not available today
            sk = {k: a.get(k) for k in ("n", "power", "cost", "cd", "element", "effect", "school")}
            sk["pierce"] = a.get("pierce", 0.0); sk["drain"] = a.get("drain", 0.0); sk["hp_cost"] = a.get("hp_cost", 0.0)
            if eternal and a.get("school") == "eye":
                sk["hp_cost"] = 0.0; sk["cd"] = max(1, sk["cd"] - 1)
            skills[aid] = sk
        return engine.make_unit(uid, ch["name"], team, d, skills, human=True, affinity=d["affinity"],
                                elem_bonus=d["elem_bonus"], crit=d["crit"], dodge_bonus=d["dodge_bonus"],
                                resist=d["resist"], school_resist=d["school_resist"],
                                hp=ch["hp"] if hp is None else hp, chakra=ch["chakra"] if chakra is None else chakra)

    def _finish(self, b, st, outcome, ev):
        res = super()._finish(b, st, outcome, ev)
        self.g.endgame.charge(b["char_id"], st.get("used", {}).get("player"))
        if st.get("flags", {}).get("tenfold"): self.g.tenfold.on_battle(b["char_id"])
        return res

class PvpService4(PvpService):
    """PvP with stat compression + counter-build tags so endgame power is an edge, not a guarantee."""
    def _create(self, a_id, b_id, kind, ref):
        import json
        g = self.g; c = self.cfg; bal = g.content.endgame.get("balance", {}).get("pvp")
        with g.db.tx() as db:
            if self.busy(a_id) or self.busy(b_id): raise GameError("opponent_busy")
            a = g.chars.get(a_id); b = g.chars.get(b_id)
            da, dbb = g.chars.derive(a), g.chars.derive(b)
            ua = g.combat.player_unit(a, hp=da["hp"], chakra=da["chakra"], uid="a", team=0)
            ub = g.combat.player_unit(b, hp=dbb["hp"], chakra=dbb["chakra"], uid="b", team=1)
            if bal: balance_pair(ua, ub, bal)
            st = engine.new_state([ua, ub], dict(g.cfg["combat"], skill_power_cap=c["skill_power_cap"]), "a", 0)
            st["pvp"] = True; st["afk"] = {"a": 0, "b": 0}
            season = g.seasons.current()
            cur = db.run("INSERT INTO pvp_battles(a_id,b_id,kind,ref_id,state,status,turn,pending,deadline,season_id,started_at) "
                         "VALUES(?,?,?,?,?,'active',0,'{}',?,?,?)",
                         (a_id, b_id, kind, ref, json.dumps(st), g.now() + c["turn_secs"], season["id"], g.now()))
            g.log.write(a_id, "pvp_start", opponent=b_id, kind=kind, battle=cur.lastrowid)
            return db.one("SELECT * FROM pvp_battles WHERE id=?", (cur.lastrowid,))

    def _finish(self, b, st, ev, forfeit=None):
        res = super()._finish(b, st, ev, forfeit)
        used = st.get("used", {})
        self.g.endgame.charge(b["a_id"], used.get("a")); self.g.endgame.charge(b["b_id"], used.get("b"))
        return res

class SeasonService4(SeasonService):
    """Competitive source of the Heartwood Fruit: the season's rank-1 player (with enough matches) receives one."""
    def _close(self, s):
        g = self.g; eg = g.content.endgame
        top = g.db.all("SELECT char_id FROM pvp_rating WHERE season_id=? AND wins+losses+draws>=? ORDER BY rating DESC,wins DESC,char_id LIMIT 1",
                       (s["id"], self.cfg["min_matches"]))
        super()._close(s)
        if top and eg:
            g.rewards.add(top[0]["char_id"], "season:%d" % s["id"], {"ryo": 0, "xp": 0, "items": {eg["fruit"]["item"]: 1}, "rank": eg.get("season_fruit_rank", 1)})

class RaidService4(RaidService):
    """The Tenfold Colossus uses the beast-style sealing window."""
    def _kill(self, bid, cycle):
        d = self.d(bid)
        if d["kind"] != "tenfold": return super()._kill(bid, cycle)
        g = self.g; now = g.now()
        cur = g.db.run("UPDATE world_bosses SET status='sealing',ends_at=? WHERE boss_id=? AND cycle=? AND status='alive' AND hp=0",
                       (now + d["rules"]["seal_window_min"] * 60, bid, cycle))
        if cur.rowcount != 1: return False
        self._distribute(bid, cycle); g.log.write(None, "boss_kill", boss=bid, cycle=cycle)
        return True
