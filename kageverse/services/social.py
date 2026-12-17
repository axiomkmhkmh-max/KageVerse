import json, re, sqlite3
from . import GameError
from .items import EconomyService
from .mission import MissionService
from .character import NAME_RE

def _clamp(x, lo, hi): return max(lo, min(hi, x))

class EconomyService23(EconomyService):
    """Adds the village tax on mission/battle income (taxes flow into the village treasury)."""
    def grant(self, cid, ryo=0, xp=0, items=None, jutsu=None, source=""):
        with self.g.db.tx():
            res = super().grant(cid, ryo, xp, items, jutsu, source)
            res["tax"] = 0
            if res["ryo"] > 0 and source.startswith(tuple(self.g.content.social["village"]["tax_sources"])):
                ch = self.g.chars.get(cid)
                if not ch["rogue"] and ch["village_id"]:
                    tax = int(res["ryo"] * self.g.gov.tax_rate(ch["village_id"]))
                    if tax > 0:
                        self.spend(cid, tax, "tax")
                        self.g.gov.deposit(ch["village_id"], tax)
                        res["tax"] = tax
            return res

class MissionService23(MissionService):
    """Role-aware mission board: band / rogue / treason / clan-restricted missions."""
    def visible(self, ch):
        out = []
        for m in self.g.content.missions.values():
            if m.get("band"): ok = bool(ch["rogue"] and ch["band_id"])
            elif m.get("rogue"): ok = bool(ch["rogue"])
            elif ch["rogue"]: ok = False
            elif m.get("race") and m["race"] != ch["race_id"]: ok = False
            elif m.get("treason"): ok = bool(ch["village_id"])
            else: ok = (not m["village"]) or m["village"] == ch["village_id"]
            if ok: out.append(m)
        return out

    def start(self, cid, mid):
        with self.g.db.tx():
            ch = self.g.chars.get(cid)
            if mid not in {m["id"] for m in self.visible(ch)}: raise GameError("mission_unavailable")
            return super().start(cid, mid)

    def claim(self, cid, mid):
        with self.g.db.tx():
            res = super().claim(cid, mid); m = self.d(mid)
            if m.get("treason"): self.g.gov.complete_treason(cid)
            if m.get("band"): self.g.bands.credit(cid, m, res)
            return res

class GovService:
    """Village government: roles, laws, treasury, elections, village missions, treason / expulsion / defection."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.social["village"]

    # ---- state ---------------------------------------------------------------------------------
    def state(self, vid):
        self.g.db.run("INSERT OR IGNORE INTO village_state(village_id) VALUES(?)", (vid,))
        return self.g.db.one("SELECT * FROM village_state WHERE village_id=?", (vid,))
    def laws(self, vid): return json.loads(self.state(vid)["laws"])
    def tax_rate(self, vid):
        on = set(self.laws(vid))
        return sum(l.get("tax", 0) for l in self.cfg["laws"] if l["id"] in on)
    def deposit(self, vid, amount):
        self.state(vid)
        self.g.db.run("UPDATE village_state SET treasury=treasury+? WHERE village_id=?", (amount, vid))
    def kage(self, vid):
        st = self.state(vid)
        return self.g.chars.get(st["kage_id"]) if st["kage_id"] else None

    # ---- roles ---------------------------------------------------------------------------------
    def role(self, ch):
        if ch["rogue"] or not ch["village_id"]: return None
        r = self.g.db.one("SELECT role FROM village_roles WHERE char_id=?", (ch["id"],))
        if r: return r["role"]
        return "elite" if ch["level"] >= self.cfg["elite_level"] else "ninja"
    def rank(self, role): return self.cfg["roles"][role]["rank"] if role else 0
    def can(self, ch, perm):
        r = self.role(ch)
        return bool(r) and perm in self.cfg["roles"][r]["perms"]
    def _need(self, cid, perm):
        ch = self.g.chars.get(cid)
        if not self.can(ch, perm): raise GameError("no_permission")
        return ch
    def members(self, vid):
        db = self.g.db
        rows = db.all("SELECT id,name,level,race_id FROM characters WHERE village_id=? AND rogue=0 AND active=1 ORDER BY level DESC,id", (vid,))
        roles = {r["char_id"]: r["role"] for r in db.all("SELECT * FROM village_roles WHERE village_id=?", (vid,))}
        for m in rows: m["role"] = roles.get(m["id"]) or ("elite" if m["level"] >= self.cfg["elite_level"] else "ninja")
        rows.sort(key=lambda m: (-self.rank(m["role"]), -m["level"], m["id"]))
        return rows

    def appoint(self, cid, target_id, role):
        g = self.g
        with g.db.tx() as db:
            ch = g.chars.get(cid); t = g.chars.get(target_id)
            if not t or target_id == cid or t["rogue"] or t["village_id"] != ch["village_id"] or ch["rogue"]: raise GameError("bad_target")
            me = self.role(ch); perms = self.cfg["roles"][me]["perms"]; trole = self.role(t)
            if trole == "kage": raise GameError("bad_target")
            may_cmd = "appoint" in perms or "appoint_commander" in perms
            if role == "deputy":
                if "appoint" not in perms: raise GameError("no_permission")
                if t["level"] < self.cfg["deputy_min_level"]: raise GameError("level_too_low", level=self.cfg["deputy_min_level"])
                db.run("DELETE FROM village_roles WHERE village_id=? AND role='deputy'", (ch["village_id"],))
            elif role == "commander":
                if not may_cmd: raise GameError("no_permission")
                n = db.one("SELECT COUNT(*) c FROM village_roles WHERE village_id=? AND role='commander'", (ch["village_id"],))["c"]
                if trole != "commander" and n >= self.cfg["max_commanders"]: raise GameError("too_many_commanders")
                if trole == "deputy": raise GameError("bad_target")
            elif role == "ninja":
                if trole == "deputy" and "appoint" not in perms: raise GameError("no_permission")
                if trole == "commander" and not may_cmd: raise GameError("no_permission")
                if trole in ("ninja", "elite"): raise GameError("bad_target")
                db.run("DELETE FROM village_roles WHERE char_id=?", (target_id,))
                g.log.write(cid, "demote", target=target_id); return
            else:
                raise GameError("bad_target")
            db.run("INSERT OR REPLACE INTO village_roles(char_id,village_id,role,since) VALUES(?,?,?,?)", (target_id, ch["village_id"], role, g.now()))
            g.log.write(cid, "appoint", target=target_id, role=role)

    # ---- laws / treasury -----------------------------------------------------------------------
    def set_law(self, cid, law_id, on):
        with self.g.db.tx() as db:
            ch = self._need(cid, "law"); vid = ch["village_id"]
            law = next((l for l in self.cfg["laws"] if l["id"] == law_id), None)
            if not law: raise GameError("unknown_law")
            cur = set(self.laws(vid))
            if on:
                if law.get("group"):
                    for o in self.cfg["laws"]:
                        if o.get("group") == law["group"]: cur.discard(o["id"])
                cur.add(law_id)
            else: cur.discard(law_id)
            db.run("UPDATE village_state SET laws=? WHERE village_id=?", (json.dumps(sorted(cur)), vid))
            self.g.log.write(cid, "set_law", law=law_id, on=bool(on))

    def law_blocks_pvp(self, a, b):
        return (not a["rogue"] and not b["rogue"] and a["village_id"] and a["village_id"] == b["village_id"]
                and "no_inner_pvp" in self.laws(a["village_id"]))

    def donate(self, cid, amount):
        with self.g.db.tx():
            ch = self.g.chars.get(cid)
            if ch["rogue"]: raise GameError("rogue_no_village")
            if amount < self.cfg["donate_min"]: raise GameError("bad_amount")
            self.g.economy.spend(cid, amount, "donate")
            self.deposit(ch["village_id"], amount)
            self.g.log.write(cid, "donate", amount=amount)

    # ---- expulsion / strikes / treason ---------------------------------------------------------
    def _make_rogue(self, cid, traitor):
        g = self.g
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            db.run("UPDATE characters SET rogue=1,traitor=?,rogue_ts=?,strikes=0 WHERE id=?", (1 if traitor else 0, g.now(), cid))
            db.run("DELETE FROM village_roles WHERE char_id=?", (cid,))
            st = self.state(ch["village_id"])
            if st["kage_id"] == cid: db.run("UPDATE village_state SET kage_id=NULL,term_end=NULL WHERE village_id=?", (ch["village_id"],))
            db.run("DELETE FROM candidates WHERE char_id=?", (cid,))
            c = g.chars.get(cid); g.chars.set_vitals(cid, c["hp"], c["chakra"])    # clamp to the new (perk-less) maximum
            g.log.write(cid, "become_rogue", traitor=bool(traitor), village=ch["village_id"])

    def _guard_target(self, cid, target_id):
        ch = self.g.chars.get(cid); t = self.g.chars.get(target_id)
        if not t or target_id == cid or t["rogue"] or t["village_id"] != ch["village_id"]: raise GameError("bad_target")
        if self.rank(self.role(ch)) <= self.rank(self.role(t)): raise GameError("no_permission")
        return t

    def expel(self, cid, target_id):
        with self.g.db.tx():
            self._need(cid, "expel"); self._guard_target(cid, target_id)
            self._make_rogue(target_id, False)
            self.g.log.write(cid, "expel", target=target_id)

    def strike(self, cid, target_id):
        with self.g.db.tx() as db:
            self._need(cid, "strike"); self._guard_target(cid, target_id)
            return self.add_strike(target_id)

    def add_strike(self, target_id):
        with self.g.db.tx() as db:
            db.run("UPDATE characters SET strikes=strikes+1 WHERE id=?", (target_id,))
            n = self.g.chars.get(target_id)["strikes"]
            if n >= self.cfg["strike_limit"]:
                self._make_rogue(target_id, True); return {"strikes": n, "expelled": True}
            return {"strikes": n, "expelled": False}

    def complete_treason(self, cid):
        self._make_rogue(cid, True)

    def treason_attack(self, cid):
        """Attack the (player) Kage in a treason duel. Win -> traitor + Kage dethroned; lose -> strike."""
        g = self.g
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if ch["rogue"]: raise GameError("rogue_no_village")
            st = self.state(ch["village_id"])
            if not st["kage_id"]: raise GameError("no_player_kage")
            if st["kage_id"] == cid: raise GameError("bad_target")
            if ch["level"] < self.cfg["treason_min_level"]: raise GameError("level_too_low", level=self.cfg["treason_min_level"])
            cd = db.one("SELECT until FROM cooldowns WHERE char_id=? AND key='treason'", (cid,))
            if cd and cd["until"] > g.now(): raise GameError("on_cooldown", secs=cd["until"] - g.now())
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,'treason',?)", (cid, g.now() + self.cfg["treason_cooldown_h"] * 3600))
            return g.pvp.direct(cid, st["kage_id"], "treason", None)

    def treason_result(self, att_id, kage_id, won):
        with self.g.db.tx():
            att = self.g.chars.get(att_id)
            if won:
                vid = att["village_id"]
                self._make_rogue(att_id, True)
                if self.cfg["treason_dethrones"]: self._vacate(vid)
            else:
                self.add_strike(att_id)

    def defect(self, cid, vid):
        """The only way to change villages: a rogue buys a pardon and swears to a new (or old) village."""
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if not ch["rogue"]: raise GameError("not_rogue")
            if vid not in g.content.villages: raise GameError("bad_target")
            left = ch["rogue_ts"] + c["defect_lock_h"] * 3600 - g.now()
            if left > 0: raise GameError("defect_locked", secs=left)
            left = ch["rogue_ts"] + c["traitor_lock_days"] * 86400 - g.now()
            if ch["traitor"] and vid == ch["village_id"] and left > 0: raise GameError("defect_locked", secs=left)
            g.req.check(cid, c["defect_cost"]); g.req.consume(cid, c["defect_cost"], "defect")
            if ch["band_id"]: g.bands.leave_any(cid)
            db.run("UPDATE characters SET village_id=?,rogue=0,traitor=0,rogue_ts=0,strikes=0 WHERE id=?", (vid, cid))
            c2 = g.chars.get(cid); g.chars.set_vitals(cid, c2["hp"], c2["chakra"])
            g.log.write(cid, "defect", village=vid)

    # ---- elections -------------------------------------------------------------------------------
    def election(self, vid):
        return self.g.db.one("SELECT * FROM elections WHERE village_id=? AND status='open' ORDER BY id DESC LIMIT 1", (vid,))

    def candidates(self, el):
        return self.g.db.all("SELECT c.char_id id, ch.name, ch.level, (SELECT COUNT(*) FROM votes v WHERE v.election_id=c.election_id "
                             "AND v.cand_id=c.char_id) votes FROM candidates c JOIN characters ch ON ch.id=c.char_id "
                             "WHERE c.election_id=? ORDER BY votes DESC, ch.level DESC, ch.id", (el["id"],))

    def tick(self, vid):
        now = self.g.now()
        with self.g.db.tx() as db:
            st = self.state(vid); el = self.election(vid)
            if el and now >= el["end_ts"]: self._tally(el)
            st = self.state(vid)
            if st["kage_id"] and st["term_end"] and now >= st["term_end"]: self._vacate(vid)

    def _vacate(self, vid):
        self.g.db.run("UPDATE village_state SET kage_id=NULL,term_end=NULL WHERE village_id=?", (vid,))
        self.g.db.run("DELETE FROM village_roles WHERE village_id=? AND role='kage'", (vid,))

    def _tally(self, el):
        g = self.g; db = g.db
        rows = [c for c in self.candidates(el) if (g.chars.get(c["id"]) or {}).get("village_id") == el["village_id"]
                and not g.chars.get(c["id"])["rogue"]]
        rows.sort(key=lambda r: (-r["votes"], -r["level"], r["id"]))
        winner = rows[0]["id"] if rows else None
        db.run("UPDATE elections SET status='closed',winner_id=? WHERE id=?", (winner, el["id"]))
        if winner:
            self._vacate(el["village_id"])
            db.run("INSERT OR REPLACE INTO village_roles(char_id,village_id,role,since) VALUES(?,?,'kage',?)", (winner, el["village_id"], g.now()))
            db.run("UPDATE village_state SET kage_id=?,term_end=? WHERE village_id=?", (winner, g.now() + self.cfg["term_days"] * 86400, el["village_id"]))
            g.log.write(winner, "elected_kage", village=el["village_id"])

    def register(self, cid):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if ch["rogue"]: raise GameError("rogue_no_village")
            vid = ch["village_id"]; self.tick(vid)
            if ch["level"] < c["kage_min_level"]: raise GameError("level_too_low", level=c["kage_min_level"])
            if g.pvp.rating(cid) < c["kage_min_rating"]: raise GameError("rating_too_low", need=c["kage_min_rating"])
            if self.state(vid)["kage_id"]: raise GameError("seat_taken")
            el = self.election(vid)
            if el and db.one("SELECT 1 x FROM candidates WHERE election_id=? AND char_id=?", (el["id"], cid)): raise GameError("already_candidate")
            g.economy.spend(cid, c["candidate_fee"], "candidacy"); self.deposit(vid, c["candidate_fee"])
            if not el:
                cur = db.run("INSERT INTO elections(village_id,status,start_ts,end_ts) VALUES(?,'open',?,?)", (vid, g.now(), g.now() + c["election_hours"] * 3600))
                el = db.one("SELECT * FROM elections WHERE id=?", (cur.lastrowid,))
            db.run("INSERT INTO candidates(election_id,char_id) VALUES(?,?)", (el["id"], cid))
            g.log.write(cid, "candidacy", election=el["id"])
            return el

    def vote(self, cid, cand_id):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if ch["rogue"]: raise GameError("rogue_no_village")
            vid = ch["village_id"]; self.tick(vid); el = self.election(vid)
            if not el: raise GameError("no_election")
            if cid == cand_id: raise GameError("bad_target")
            if ch["level"] < c["vote_min_level"] or g.now() - ch["created_at"] < c["vote_min_age_h"] * 3600: raise GameError("vote_not_allowed")
            if not db.one("SELECT 1 x FROM candidates WHERE election_id=? AND char_id=?", (el["id"], cand_id)): raise GameError("bad_target")
            try: db.run("INSERT INTO votes(election_id,voter_id,cand_id) VALUES(?,?,?)", (el["id"], cid, cand_id))
            except sqlite3.IntegrityError: raise GameError("already_voted")
            g.log.write(cid, "vote", election=el["id"], cand=cand_id)

    # ---- village missions (announced by the Kage, paid from the treasury) -----------------------
    def mission_type(self, tid): return next((t for t in self.cfg["mission_types"] if t["id"] == tid), None)

    def announce_mission(self, cid, type_id, ryo, slots):
        g = self.g; lim = self.cfg["mission_limits"]
        with g.db.tx() as db:
            ch = self._need(cid, "announce"); vid = ch["village_id"]; t = self.mission_type(type_id)
            if not t or not (lim["min_ryo"] <= ryo <= lim["max_ryo"]) or not (1 <= slots <= lim["max_slots"]): raise GameError("bad_amount")
            n = db.one("SELECT COUNT(*) c FROM village_missions WHERE village_id=? AND status='open'", (vid,))["c"]
            if n >= lim["max_open"]: raise GameError("too_many_missions")
            total = ryo * slots
            cur = db.run("UPDATE village_state SET treasury=treasury-? WHERE village_id=? AND treasury>=?", (total, vid, total))
            if cur.rowcount != 1: raise GameError("treasury_low", need=total)
            db.run("INSERT INTO village_missions(village_id,type_id,ryo,xp,slots,level_req,duration_min,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                   (vid, type_id, ryo, int(ryo * t["xp_per_ryo"]), slots, t["level_req"], t["duration_min"], cid, g.now()))
            g.log.write(cid, "announce_mission", type=type_id, ryo=ryo, slots=slots)

    def vm_list(self, vid):
        return self.g.db.all("SELECT * FROM village_missions WHERE village_id=? AND status='open' AND taken<slots ORDER BY id DESC LIMIT 10", (vid,))

    def vm_active(self, cid):
        return self.g.db.one("SELECT r.*,m.ryo,m.xp,m.type_id FROM village_mission_runs r JOIN village_missions m ON m.id=r.mission_id "
                             "WHERE r.char_id=? AND r.claimed=0", (cid,))

    def vm_accept(self, cid, mid):
        g = self.g
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            m = db.one("SELECT * FROM village_missions WHERE id=?", (mid,))
            if not m or ch["rogue"] or m["village_id"] != ch["village_id"] or m["status"] != "open": raise GameError("unknown_mission")
            if ch["level"] < m["level_req"]: raise GameError("level_too_low", level=m["level_req"])
            if self.vm_active(cid): raise GameError("mission_active")
            cur = db.run("UPDATE village_missions SET taken=taken+1 WHERE id=? AND status='open' AND taken<slots", (mid,))
            if cur.rowcount != 1: raise GameError("mission_full")
            try: db.run("INSERT INTO village_mission_runs(mission_id,char_id,ready_at) VALUES(?,?,?)", (mid, cid, g.now() + int(m["duration_min"] * 60 * g.cfg["time_scale"])))
            except sqlite3.IntegrityError: raise GameError("mission_done")

    def vm_claim(self, cid):
        g = self.g
        with g.db.tx() as db:
            r = self.vm_active(cid)
            if not r: raise GameError("mission_not_active")
            if g.now() < r["ready_at"]: raise GameError("mission_not_ready", secs=r["ready_at"] - g.now())
            cur = db.run("UPDATE village_mission_runs SET claimed=1 WHERE mission_id=? AND char_id=? AND claimed=0", (r["mission_id"], cid))
            if cur.rowcount != 1: raise GameError("mission_not_active")
            g.economy.earn(cid, r["ryo"], "vmission"); lv = g.chars.add_xp(cid, r["xp"])
            m = db.one("SELECT taken,slots FROM village_missions WHERE id=?", (r["mission_id"],))
            return {"ryo": r["ryo"], "xp": lv["xp"], "levels": lv["levels"]}

class WarService:
    """Wars between villages (and outlaw bands vs villages): declare -> prepare -> fight (PvP) -> resolve."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.social["war"]

    def get(self, wid): return self.g.db.one("SELECT * FROM wars WHERE id=?", (wid,))
    def current_village(self, vid):
        return self.g.db.one("SELECT * FROM wars WHERE status IN ('declared','active') AND (def_id=? OR (att_type='village' AND att_id=?)) LIMIT 1", (vid, vid))
    def current_band(self, bid):
        return self.g.db.one("SELECT * FROM wars WHERE status IN ('declared','active') AND att_type='band' AND att_id=? LIMIT 1", (str(bid),))
    def history(self, vid, limit=8):
        return self.g.db.all("SELECT * FROM wars WHERE def_id=? OR (att_type='village' AND att_id=?) ORDER BY id DESC LIMIT ?", (vid, vid, limit))

    def side(self, w, ch):
        if ch["rogue"]:
            return "att" if (w["att_type"] == "band" and ch["band_id"] and str(ch["band_id"]) == w["att_id"]) else None
        if ch["village_id"] == w["def_id"]: return "def"
        if w["att_type"] == "village" and ch["village_id"] == w["att_id"]: return "att"
        return None

    def _check_target(self, target):
        if target not in self.g.content.villages: raise GameError("bad_target")
        if self.current_village(target): raise GameError("war_target_busy")

    def _insert(self, att_type, att_id, target, cost, cid):
        g = self.g; c = self.cfg; now = g.now()
        recent = g.db.one("SELECT 1 x FROM wars WHERE def_id=? AND att_id=? AND status='ended' AND end_ts>?", (target, att_id, now - c["pair_cooldown_days"] * 86400))
        if recent: raise GameError("war_cooldown")
        start = now + c["prep_hours"] * 3600
        cur = g.db.run("INSERT INTO wars(att_type,att_id,def_id,status,declared_at,start_ts,end_ts,declared_by,stake) VALUES(?,?,?,'declared',?,?,?,?,?)",
                       (att_type, att_id, target, now, start, start + c["duration_hours"] * 3600, cid, cost))
        g.log.write(cid, "declare_war", type=att_type, att=att_id, target=target)
        return g.db.one("SELECT * FROM wars WHERE id=?", (cur.lastrowid,))

    def declare_village(self, cid, target):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            self.tick()
            ch = g.gov._need(cid, "war"); vid = ch["village_id"]
            if target == vid: raise GameError("bad_target")
            self._check_target(target)
            if self.current_village(vid): raise GameError("war_exists")
            cost = c["declare_cost"]
            cur = db.run("UPDATE village_state SET treasury=treasury-? WHERE village_id=? AND treasury>=?", (cost, vid, cost))
            if cur.rowcount != 1: raise GameError("treasury_low", need=cost)
            return self._insert("village", vid, target, cost, cid)

    def declare_band(self, cid, target):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            self.tick()
            b = g.bands.of(cid)
            if not b or b["leader_id"] != cid: raise GameError("not_leader")
            self._check_target(target)
            if self.current_band(b["id"]): raise GameError("war_exists")
            cost = c["band_declare_cost"]
            cur = db.run("UPDATE bands SET treasury=treasury-? WHERE id=? AND treasury>=?", (cost, b["id"], cost))
            if cur.rowcount != 1: raise GameError("treasury_low", need=cost)
            return self._insert("band", str(b["id"]), target, cost, cid)

    def join(self, cid, wid):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            self.tick(); w = self.get(wid); ch = g.chars.get(cid)
            if not w or w["status"] not in ("declared", "active"): raise GameError("war_not_active")
            side = self.side(w, ch)
            if not side: raise GameError("not_in_war")
            if ch["level"] < c["min_level"]: raise GameError("level_too_low", level=c["min_level"])
            if db.one("SELECT 1 x FROM war_members WHERE war_id=? AND char_id=?", (wid, cid)): raise GameError("already_joined")
            n = db.one("SELECT COUNT(*) c FROM war_members WHERE war_id=? AND side=?", (wid, side))["c"]
            if n >= c["max_participants"]: raise GameError("war_full")
            db.run("INSERT INTO war_members(war_id,char_id,side) VALUES(?,?,?)", (wid, cid, side))
            return side

    def member(self, wid, cid): return self.g.db.one("SELECT * FROM war_members WHERE war_id=? AND char_id=?", (wid, cid))
    def targets(self, wid, cid, limit=8):
        me = self.member(wid, cid)
        if not me: return []
        return self.g.db.all("SELECT m.char_id id,c.name,c.level,m.points FROM war_members m JOIN characters c ON c.id=m.char_id "
                             "WHERE m.war_id=? AND m.side<>? ORDER BY c.level DESC, c.id LIMIT ?", (wid, me["side"], limit))
    def scoreboard(self, wid, limit=5):
        return self.g.db.all("SELECT c.name,m.points,m.fights,m.side FROM war_members m JOIN characters c ON c.id=m.char_id "
                             "WHERE m.war_id=? ORDER BY m.points DESC, m.char_id LIMIT ?", (wid, limit))

    def attack(self, cid, wid, target_id):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            self.tick(); w = self.get(wid)
            if not w or w["status"] != "active": raise GameError("war_not_active")
            me = self.member(wid, cid); tm = self.member(wid, target_id)
            if not me: raise GameError("not_joined")
            if not tm or tm["side"] == me["side"]: raise GameError("bad_target")
            if me["fights"] >= c["max_fights"]: raise GameError("war_fights_cap")
            key = "wr:%d" % target_id
            r = db.one("SELECT n FROM counters WHERE char_id=? AND key=? AND day=?", (cid, key, g.day()))
            if r and r["n"] >= c["pair_daily"]: raise GameError("war_pair_cap")
            b = g.pvp.direct(cid, target_id, "war", wid)
            db.run("INSERT INTO counters(char_id,key,day,n) VALUES(?,?,?,1) ON CONFLICT(char_id,key,day) DO UPDATE SET n=n+1", (cid, key, g.day()))
            return b

    def record(self, wid, winner, loser):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            w = self.get(wid)
            if not w or w["status"] != "active" or g.now() >= w["end_ts"]: return 0
            wm = self.member(wid, winner); lm = self.member(wid, loser)
            if not wm or not lm: return 0
            diff = g.chars.get(loser)["level"] - g.chars.get(winner)["level"]
            pts = c["win_points"] + _clamp(diff, 0, c["level_bonus_cap"])
            db.run("UPDATE war_members SET fights=fights+1 WHERE war_id=? AND char_id IN (?,?)", (wid, winner, loser))
            db.run("UPDATE war_members SET points=points+? WHERE war_id=? AND char_id=?", (pts, wid, winner))
            col = "att_score" if wm["side"] == "att" else "def_score"
            db.run("UPDATE wars SET %s=%s+? WHERE id=?" % (col, col), (pts, wid))
            return pts

    def record_draw(self, wid, a, b):
        self.g.db.run("UPDATE war_members SET fights=fights+1 WHERE war_id=? AND char_id IN (?,?)", (wid, a, b))

    def tick(self):
        g = self.g; now = g.now()
        with g.db.tx() as db:
            db.run("UPDATE wars SET status='active' WHERE status='declared' AND start_ts<=?", (now,))
            for w in db.all("SELECT * FROM wars WHERE status='active' AND end_ts<=?", (now,)): self._end(w)

    def _credit_side(self, w, side, amount):
        if amount <= 0: return
        if side == "def" or w["att_type"] == "village":
            vid = w["def_id"] if side == "def" else w["att_id"]
            self.g.gov.deposit(vid, amount)
        else:
            self.g.db.run("UPDATE bands SET treasury=treasury+? WHERE id=?", (amount, int(w["att_id"])))

    def _end(self, w):
        g = self.g; c = self.cfg; db = g.db
        winner = "att" if w["att_score"] > w["def_score"] else "def" if w["def_score"] > w["att_score"] else "draw"
        cur = db.run("UPDATE wars SET status='ended',winner=? WHERE id=? AND status='active'", (winner, w["id"]))
        if cur.rowcount != 1: return
        if winner == "draw": self._credit_side(w, "att", w["stake"])                 # stake refunded
        else: self._credit_side(w, winner, int(w["stake"] * c["prize_mult"]))
        for m in db.all("SELECT * FROM war_members WHERE war_id=?", (w["id"],)):
            if m["fights"] < c["min_fights_reward"]: continue
            key = "draw" if winner == "draw" else "win" if m["side"] == winner else "lose"
            g.rewards.add(m["char_id"], "war:%d" % w["id"], {**c["rewards"][key], "war": w["id"], "result": key})
        # war service law: members who skipped the war earn a strike
        vills = [w["def_id"]] + ([w["att_id"]] if w["att_type"] == "village" else [])
        for vid in vills:
            if "war_service" not in g.gov.laws(vid): continue
            for m in db.all("SELECT id FROM characters WHERE village_id=? AND rogue=0 AND active=1 AND level>=?", (vid, c["min_level"])):
                if not db.one("SELECT 1 x FROM war_members WHERE war_id=? AND char_id=?", (w["id"], m["id"])):
                    g.gov.add_strike(m["id"])
        g.log.write(None, "war_end", war=w["id"], winner=winner)

class BandService:
    """Outlaw bands (max 2 world-wide, max 5 members): missions, treasury, raids on villages, heists."""
    def __init__(self, g): self.g = g
    @property
    def cfg(self): return self.g.content.social["band"]

    def get(self, bid): return self.g.db.one("SELECT * FROM bands WHERE id=?", (bid,))
    def of(self, cid):
        ch = self.g.chars.get(cid)
        if not ch["band_id"]: return None
        b = self.get(ch["band_id"])
        return b if b and b["status"] == "active" else None
    def members(self, bid):
        return self.g.db.all("SELECT id,name,level FROM characters WHERE band_id=? ORDER BY (id=(SELECT leader_id FROM bands WHERE id=?)) DESC, level DESC, id", (bid, bid))
    def ranking(self, limit=5):
        return self.g.db.all("SELECT * FROM bands WHERE status='active' ORDER BY points DESC, id LIMIT ?", (limit,))
    def active_count(self): return self.g.db.one("SELECT COUNT(*) c FROM bands WHERE status='active'")["c"]

    def create(self, cid, name):
        g = self.g; c = self.cfg
        name = " ".join(name.split())
        with g.db.tx() as db:
            ch = g.chars.get(cid)
            if not ch["rogue"]: raise GameError("not_rogue")
            if ch["band_id"]: raise GameError("already_in_band")
            if not (c["name_min"] <= len(name) <= c["name_max"]) or not NAME_RE.match(name): raise GameError("bad_name")
            if self.active_count() >= c["max_bands"]: raise GameError("bands_full")
            if db.one("SELECT 1 x FROM bands WHERE name=?", (name,)): raise GameError("name_taken")
            g.req.check(cid, c["create"]); g.req.consume(cid, c["create"], "band_create")
            cur = db.run("INSERT INTO bands(name,leader_id,created_at) VALUES(?,?,?)", (name, cid, g.now()))
            db.run("UPDATE characters SET band_id=? WHERE id=?", (cur.lastrowid, cid))
            g.log.write(cid, "band_create", name=name)
            return self.get(cur.lastrowid)

    def invite(self, cid, target_name):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            b = self.of(cid)
            if not b or b["leader_id"] != cid: raise GameError("not_leader")
            if len(self.members(b["id"])) >= c["max_members"]: raise GameError("band_full")
            t = db.one("SELECT * FROM characters WHERE name=? AND active=1", (" ".join(target_name.split()),))
            if not t: raise GameError("player_not_found")
            if not t["rogue"] or t["band_id"] or t["level"] < c["join_level"]: raise GameError("bad_target")
            db.run("INSERT OR REPLACE INTO band_invites(band_id,char_id,created_at) VALUES(?,?,?)", (b["id"], t["id"], g.now()))
            return t

    def invites(self, cid):
        ttl = self.cfg["invite_expire_h"] * 3600
        return self.g.db.all("SELECT i.band_id,b.name FROM band_invites i JOIN bands b ON b.id=i.band_id WHERE i.char_id=? AND b.status='active' AND i.created_at>?", (cid, self.g.now() - ttl))

    def accept(self, cid, band_id):
        g = self.g; c = self.cfg
        with g.db.tx() as db:
            ch = g.chars.get(cid); b = self.get(band_id)
            if not ch["rogue"]: raise GameError("not_rogue")
            if ch["band_id"]: raise GameError("already_in_band")
            if not b or b["status"] != "active" or not any(i["band_id"] == band_id for i in self.invites(cid)): raise GameError("invite_gone")
            if len(self.members(band_id)) >= c["max_members"]: raise GameError("band_full")
            db.run("UPDATE characters SET band_id=? WHERE id=?", (band_id, cid))
            db.run("DELETE FROM band_invites WHERE char_id=?", (cid,))
            g.log.write(cid, "band_join", band=band_id)

    def leave_any(self, cid):
        """Used by defection: leaders disband, members just leave."""
        b = self.of(cid)
        if b and b["leader_id"] == cid: self._disband(b)
        else: self.g.db.run("UPDATE characters SET band_id=NULL WHERE id=?", (cid,))

    def leave(self, cid):
        with self.g.db.tx():
            b = self.of(cid)
            if not b: raise GameError("no_band")
            if b["leader_id"] == cid: raise GameError("leader_cannot_leave")
            self.g.db.run("UPDATE characters SET band_id=NULL WHERE id=?", (cid,))

    def kick(self, cid, target_id):
        with self.g.db.tx():
            b = self.of(cid); t = self.g.chars.get(target_id)
            if not b or b["leader_id"] != cid: raise GameError("not_leader")
            if not t or target_id == cid or t["band_id"] != b["id"]: raise GameError("bad_target")
            self.g.db.run("UPDATE characters SET band_id=NULL WHERE id=?", (target_id,))

    def _disband(self, b):
        db = self.g.db
        db.run("UPDATE characters SET band_id=NULL WHERE band_id=?", (b["id"],))
        db.run("UPDATE bands SET status='disbanded' WHERE id=?", (b["id"],))
        db.run("DELETE FROM band_invites WHERE band_id=?", (b["id"],))

    def disband(self, cid):
        with self.g.db.tx():
            b = self.of(cid)
            if not b or b["leader_id"] != cid: raise GameError("not_leader")
            self._disband(b)

    def credit(self, cid, m, res):
        b = self.of(cid)
        if not b: return
        cut = int(res["ryo"] * self.cfg["mission_cut"])
        self.g.db.run("UPDATE bands SET points=points+?,treasury=treasury+? WHERE id=?", (m.get("band_points", 10), cut, b["id"]))

    def donate(self, cid, amount):
        with self.g.db.tx() as db:
            b = self.of(cid)
            if not b: raise GameError("no_band")
            if amount < 100: raise GameError("bad_amount")
            self.g.economy.spend(cid, amount, "band_donate")
            db.run("UPDATE bands SET treasury=treasury+? WHERE id=?", (amount, b["id"]))

    def heist(self, cid, village_id):
        """Band-only gameplay: raid a village treasury while at war with it. Risky, with a cooldown."""
        g = self.g; h = self.cfg["heist"]
        with g.db.tx() as db:
            b = self.of(cid)
            if not b or b["leader_id"] != cid: raise GameError("not_leader")
            g.wars.tick()
            w = db.one("SELECT * FROM wars WHERE status='active' AND att_type='band' AND att_id=? AND def_id=?", (str(b["id"]), village_id))
            if not w: raise GameError("heist_need_war")
            cd = db.one("SELECT until FROM cooldowns WHERE char_id=? AND key='heist'", (-b["id"],))
            if cd and cd["until"] > g.now(): raise GameError("on_cooldown", secs=cd["until"] - g.now())
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,'heist',?)", (-b["id"], g.now() + h["cooldown_h"] * 3600))
            ms = self.members(b["id"]); avg = sum(m["level"] for m in ms) / len(ms)
            vavg = db.one("SELECT COALESCE(AVG(level),1) a FROM characters WHERE village_id=? AND rogue=0 AND active=1", (village_id,))["a"]
            chance = _clamp(h["base"] + h["per_level"] * (avg - vavg), h["min"], h["max"])
            if g.rng.random() < chance:
                vs = g.gov.state(village_id)
                loot = min(int(vs["treasury"] * h["loot_pct"]), h["loot_cap"])
                if loot > 0:
                    cur = db.run("UPDATE village_state SET treasury=treasury-? WHERE village_id=? AND treasury>=?", (loot, village_id, loot))
                    if cur.rowcount != 1: loot = 0
                cut = int(loot * h["band_cut"]); share = (loot - cut) // len(ms)
                db.run("UPDATE bands SET treasury=treasury+?,points=points+25 WHERE id=?", (cut, b["id"]))
                if share > 0:
                    for m in ms: g.rewards.add(m["id"], "heist", {"ryo": share, "xp": 0, "items": {}})
                g.log.write(cid, "heist", ok=True, loot=loot)
                return {"success": True, "loot": loot, "chance": chance}
            pen = min(b["treasury"], h["fail_penalty"])
            db.run("UPDATE bands SET treasury=treasury-? WHERE id=?", (pen, b["id"]))
            g.log.write(cid, "heist", ok=False, penalty=pen)
            return {"success": False, "penalty": pen, "chance": chance}
