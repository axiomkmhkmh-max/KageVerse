import json
from . import GameError
from ..combat import engine
from ..combat.engine import CombatError

class BossService:
    def __init__(self, g): self.g = g
    def d(self, eid):
        e = self.g.content.enemies.get(eid)
        if not e: raise GameError("unknown_enemy")
        return e
    def catalog(self): return sorted(self.g.content.enemies.values(), key=lambda e: (e["level_req"], e["id"]))
    def _scale(self, minutes): return int(minutes * 60 * self.g.cfg["time_scale"])

    def availability(self, cid, eid):
        """(None | reason_code, params). Used by UI to disable buttons with a reason."""
        e = self.d(eid); ch = self.g.chars.get(cid)
        if ch["level"] < e["level_req"]: return "level_too_low", {"level": e["level_req"]}
        cd = self.g.db.one("SELECT until FROM cooldowns WHERE char_id=? AND key=?", (cid, "en:" + eid))
        if cd and cd["until"] > self.g.now(): return "on_cooldown", {"secs": cd["until"] - self.g.now()}
        if self.attempts_left(cid, eid) <= 0: return "no_attempts", {}
        return None, {}

    def attempts_left(self, cid, eid):
        e = self.d(eid)
        r = self.g.db.one("SELECT n FROM counters WHERE char_id=? AND key=? AND day=?", (cid, "en:" + eid, self.g.day()))
        return e["daily_attempts"] - (r["n"] if r else 0)

    def use_attempt(self, cid, eid):
        db = self.g.db
        db.run("INSERT OR IGNORE INTO counters(char_id,key,day,n) VALUES(?,?,?,0)", (cid, "en:" + eid, self.g.day()))
        db.run("UPDATE counters SET n=n+1 WHERE char_id=? AND key=? AND day=?", (cid, "en:" + eid, self.g.day()))

    def set_cooldown(self, cid, eid):
        e = self.d(eid)
        self.g.db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,?,?)",
                      (cid, "en:" + eid, self.g.now() + self._scale(e["cooldown_min"])))

    def build_unit(self, e, uid="enemy", team=1):
        return engine.make_unit(uid, e["n"], team, e["stats"], skills=json.loads(json.dumps(e["skills"])), ai=e["ai"], enrage=e["enrage"])

    def roll_rewards(self, e):
        rng = self.g.rng
        ryo = rng.randint(*e["reward"]["ryo"])
        items = {}
        for d in e["drops"]:
            if rng.random() < d["chance"]:
                items[d["item"]] = items.get(d["item"], 0) + rng.randint(d["min"], d["max"])
        return {"ryo": ryo, "xp": e["reward"]["xp"], "items": items}

class CombatService:
    def __init__(self, g): self.g = g

    def active(self, cid):
        return self.g.db.one("SELECT * FROM battles WHERE char_id=? AND status='active'", (cid,))

    def state(self, battle):
        return json.loads(battle["state"])

    def player_unit(self, ch, hp=None, chakra=None, uid="player", team=0):
        """Builds a combat unit for a character: learned jutsu + eye/beast abilities. Shared by PvE, raids and PvP."""
        g = self.g; cid = ch["id"]; d = g.chars.derive(ch)
        skills = {}
        for jid in g.jutsu.learned(cid):
            j = g.content.jutsu[jid]
            skills[jid] = {"n": j["n"], "power": j["power"], "cost": j["cost"], "cd": j["cd"],
                           "element": j["element"], "effect": j["effect"]}
        eternal = g.eyes.eternal(cid)
        for aid in g.eyes.abilities(cid) + g.beasts.abilities(cid):
            a = g.content.abilities[aid]
            sk = {k: a.get(k) for k in ("n", "power", "cost", "cd", "element", "effect")}
            sk["pierce"] = a.get("pierce", 0.0); sk["drain"] = a.get("drain", 0.0); sk["hp_cost"] = a.get("hp_cost", 0.0)
            if eternal and not aid.startswith("bs_"):
                sk["hp_cost"] = 0.0; sk["cd"] = max(1, sk["cd"] - 1)
            skills[aid] = sk
        return engine.make_unit(uid, ch["name"], team, d, skills, human=True, affinity=d["affinity"],
                                elem_bonus=d["elem_bonus"], crit=d["crit"], dodge_bonus=d["dodge_bonus"],
                                hp=ch["hp"] if hp is None else hp, chakra=ch["chakra"] if chakra is None else chakra)

    def start(self, user_id, eid):
        cid = self.g.chars.require_active(user_id)["id"]
        with self.g.db.tx() as db:
            ch = self.g.chars.refresh(cid)
            if self.active(cid) or self.g.pvp.active(cid): raise GameError("already_in_battle")
            reason, p = self.g.bosses.availability(cid, eid)
            if reason: raise GameError(reason, **p)
            e = self.g.bosses.d(eid)
            st = engine.new_state([self.player_unit(ch), self.g.bosses.build_unit(e)], self.g.cfg["combat"], "player")
            self.g.bosses.use_attempt(cid, eid)
            cur = db.run("INSERT INTO battles(char_id,kind,enemy_id,state,status,started_at) VALUES(?,?,?,?,'active',?)",
                         (cid, e["kind"], eid, json.dumps(st), self.g.now()))
            self.g.log.write(cid, "battle_start", enemy=eid, battle=cur.lastrowid)
            return db.one("SELECT * FROM battles WHERE id=?", (cur.lastrowid,))

    def get_for(self, user_id, battle_id):
        ch = self.g.chars.by_user(user_id)
        b = self.g.db.one("SELECT * FROM battles WHERE id=?", (battle_id,))
        if not ch or not b or b["char_id"] != ch["id"]: raise GameError("battle_not_found")
        return b

    def act(self, user_id, battle_id, turn, action):
        """One player action = one round. `turn` guards against stale/duplicate button presses."""
        with self.g.db.tx() as db:
            b = self.get_for(user_id, battle_id)
            if b["status"] != "active": raise GameError("battle_over")
            if b["turn"] != turn: raise GameError("stale_button")
            cid = b["char_id"]; st = self.state(b)
            if action["type"] == "flee":
                return self._finish(b, st, "fled", [])
            a = dict(action)
            if a["type"] == "item":
                row = self.g.inventory.row(cid, a["inv_id"])
                dh, dc = self.g.inventory.consumable_effect(cid, row["item_id"])
                pu = st["units"]["player"]
                if (dh == 0 or pu["hp"] >= pu["max_hp"]) and (dc == 0 or pu["chakra"] >= pu["max_chakra"]):
                    raise GameError("already_full")
                self.g.inventory.remove(cid, row["item_id"], 1)
                a = {"type": "item", "hp": dh, "chakra": dc}
            try:
                engine.validate(st, "player", a)
            except CombatError as e:
                raise GameError(e.code, **e.params)
            if a["type"] == "skill" and str(a.get("skill", "")).startswith("bs_"):
                st.setdefault("flags", {})["beast"] = True      # beast power used -> mastery on finish
            ev = engine.step(st, {"player": a}, self.g.rng)
            if st["status"] != "active":
                return self._finish(b, st, st["status"], ev)
            db.run("UPDATE battles SET state=?,turn=turn+1 WHERE id=? AND status='active'", (json.dumps(st), b["id"]))
            return {"events": ev, "state": st, "finished": False, "turn": b["turn"] + 1, "rewards": None, "battle_id": b["id"]}

    def _finish(self, b, st, outcome, ev):
        db = self.g.db; cid = b["char_id"]
        cur = db.run("UPDATE battles SET status=?,state=?,ended_at=? WHERE id=? AND status='active'",
                     (outcome, json.dumps(st), self.g.now(), b["id"]))
        if cur.rowcount != 1: raise GameError("battle_over")      # reward can only be paid once
        pu = st["units"]["player"]
        d = self.g.chars.derive(self.g.chars.get(cid))
        hp = max(1, int(d["hp"] * self.g.cfg["combat"]["defeat_hp_pct"])) if outcome == "lost" else max(1, pu["hp"])
        self.g.chars.set_vitals(cid, hp, pu["chakra"])
        used_beast = st.get("flags", {}).get("beast")
        if b["kind"] == "raid":
            raid = self.g.raids.settle(b, st, outcome)
            if used_beast: self.g.beasts.on_battle(cid)
            self.g.log.write(cid, "battle_end", battle=b["id"], outcome=outcome, raid=raid)
            return {"events": ev, "state": st, "finished": True, "outcome": outcome, "rewards": None, "raid": raid,
                    "battle_id": b["id"], "turn": b["turn"]}
        self.g.bosses.set_cooldown(cid, b["enemy_id"])
        rewards = None
        if outcome == "won":
            e = self.g.bosses.d(b["enemy_id"])
            r = self.g.bosses.roll_rewards(e)
            rewards = self.g.economy.grant(cid, r["ryo"], r["xp"], r["items"], source="battle:%d" % b["id"])
            if used_beast: self.g.beasts.on_battle(cid)
        self.g.log.write(cid, "battle_end", battle=b["id"], outcome=outcome, rewards=rewards)
        return {"events": ev, "state": st, "finished": True, "outcome": outcome, "rewards": rewards,
                "battle_id": b["id"], "turn": b["turn"]}
