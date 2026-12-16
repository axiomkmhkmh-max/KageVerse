import re
from . import GameError

STATS = ("hp", "chakra", "atk", "def", "spd")
NAME_RE = re.compile(r"^\w+(?: \w+)*$", re.UNICODE)

class RaceService:
    def __init__(self, g): self.g = g
    def table(self):
        """[(race, probability)] over enabled races — the configurable, inspectable roll table."""
        rs = [r for r in self.g.content.races.values() if r["enabled"]]
        tot = sum(r["weight"] for r in rs)
        return [(r, r["weight"] / tot) for r in rs]
    def roll(self):
        rs = [r for r, _ in self.table()]
        return self.g.rng.choices(rs, weights=[r["weight"] for r in rs])[0]

class VillageService:
    def __init__(self, g): self.g = g
    def roll(self):
        vs = list(self.g.content.villages.values())
        return self.g.rng.choices(vs, weights=[v["weight"] for v in vs])[0]
    def member_count(self, vid):
        return self.g.db.one("SELECT COUNT(*) c FROM characters WHERE village_id=? AND active=1", (vid,))["c"]
    def ranking(self, vid=None, limit=10):
        q = "SELECT name,level,xp,race_id,village_id FROM characters WHERE active=1"
        a = ()
        if vid: q += " AND village_id=?"; a = (vid,)
        return self.g.db.all(q + " ORDER BY level DESC, xp DESC, id ASC LIMIT ?", a + (limit,))
    def position(self, ch):
        r = self.g.db.one("SELECT COUNT(*)+1 p FROM characters WHERE active=1 AND village_id=? AND "
                          "(level>? OR (level=? AND xp>?))", (ch["village_id"], ch["level"], ch["level"], ch["xp"]))
        return r["p"]
    def change(self, *a, **k):
        raise GameError("village_permanent")  # unlocked only by phase-3 systems

class CharacterService:
    def __init__(self, g): self.g = g

    # ---- lookup -------------------------------------------------------
    def get(self, char_id): return self.g.db.one("SELECT * FROM characters WHERE id=?", (char_id,))
    def by_user(self, user_id): return self.g.db.one("SELECT * FROM characters WHERE user_id=?", (user_id,))
    def require_active(self, user_id):
        ch = self.by_user(user_id)
        if not ch or not ch["active"]: raise GameError("no_character")
        return self.refresh(ch["id"])

    # ---- creation flow ------------------------------------------------
    def create(self, user_id, name):
        name = " ".join(name.split())
        r = self.g.cfg["name_rules"]
        if not (r["min"] <= len(name) <= r["max"]) or not NAME_RE.match(name): raise GameError("bad_name")
        with self.g.db.tx() as db:
            if self.by_user(user_id): raise GameError("has_character")
            if db.one("SELECT 1 x FROM characters WHERE name=?", (name,)): raise GameError("name_taken")
            now = self.g.now()
            db.run("INSERT INTO characters(user_id,name,age_base,born_ts,regen_ts,created_at) VALUES(?,?,?,?,?,?)",
                   (user_id, name, self.g.cfg["age"]["start"], now, now, now))
            ch = self.by_user(user_id)
            self.g.log.write(ch["id"], "create", name=name)
            return ch

    def roll_race(self, user_id):
        with self.g.db.tx() as db:
            ch = self.by_user(user_id)
            if not ch: raise GameError("no_character")
            if ch["race_rolled"]: raise GameError("already_rolled")
            race = self.g.races.roll()
            db.run("UPDATE characters SET race_id=?,race_rolled=1 WHERE id=? AND race_rolled=0", (race["id"], ch["id"]))
            self.g.log.write(ch["id"], "roll_race", race=race["id"])
            self._activate_if_ready(ch["id"])
            return race

    def roll_village(self, user_id):
        with self.g.db.tx() as db:
            ch = self.by_user(user_id)
            if not ch: raise GameError("no_character")
            if ch["village_rolled"]: raise GameError("already_rolled")
            v = self.g.villages.roll()
            db.run("UPDATE characters SET village_id=?,village_rolled=1 WHERE id=? AND village_rolled=0", (v["id"], ch["id"]))
            self.g.log.write(ch["id"], "roll_village", village=v["id"])
            self._activate_if_ready(ch["id"])
            return v

    def _activate_if_ready(self, cid):
        ch = self.get(cid)
        if ch["active"] or not (ch["race_rolled"] and ch["village_rolled"]): return
        st = self.g.cfg["start"]
        self.g.db.run("UPDATE characters SET active=1,ryo=? WHERE id=?", (st["ryo"], cid))
        for item, qty in st["items"].items(): self.g.inventory.add(cid, item, qty)
        for item in st["equip"]:
            row = self.g.db.one("SELECT id FROM inventory WHERE char_id=? AND item_id=? LIMIT 1", (cid, item))
            self.g.inventory.equip(cid, row["id"])
        self.g.jutsu.grant(cid, self.g.jutsu.starter_for(self.get(cid)), silent=True)
        d = self.derive(self.get(cid))
        self.g.db.run("UPDATE characters SET hp=?,chakra=?,regen_ts=? WHERE id=?",
                      (d["hp"], d["chakra"], self.g.now(), cid))
        self.g.log.write(cid, "activate")

    # ---- derived data -------------------------------------------------
    def base_stat(self, stat, level):
        a, b = self.g.cfg["growth"][stat]
        return a + b * (level - 1)

    def rank(self, level):
        r = self.g.cfg["ranks"][0]
        for x in self.g.cfg["ranks"]:
            if level >= x["min_level"]: r = x
        return r

    def age(self, ch):
        a = self.g.cfg["age"]
        years = (self.g.now() - ch["born_ts"]) // int(a["real_hours_per_year"] * 3600)
        return min(a["max"], ch["age_base"] + years)

    def xp_needed(self, level):
        l = self.g.cfg["level"]
        return int(l["xp_base"] * level ** l["xp_exp"])

    def derive(self, ch):
        c = self.g.content
        race = c.races.get(ch["race_id"]) or {"mult": {}, "traits": {}, "affinity": None, "banned": []}
        vil = c.villages.get(ch["village_id"]) or {"perks": {}}
        perks = vil["perks"]
        out = {}
        for s in STATS:
            v = self.base_stat(s, ch["level"]) * race["mult"].get(s, 1.0) * perks.get("stats_mult", {}).get(s, 1.0)
            out[s] = v
        per = self.g.cfg["upgrade"]["per_level_bonus"]
        for row in self.g.inventory.equipped(ch["id"]):
            for s, val in c.items[row["item_id"]]["stats"].items():
                out[s] += val * (1 + per * row["upgrade"])
        cb = self.g.cfg["combat"]
        tr = race["traits"]
        out = {k: int(round(v)) for k, v in out.items()}
        out["crit"] = min(cb["crit_cap"], cb["crit_base"] + cb["crit_per_spd"] * out["spd"] + tr.get("crit_bonus", 0))
        out["dodge_bonus"] = tr.get("dodge_bonus", 0.0)
        out["regen_mult"] = tr.get("regen_mult", 1.0)
        out["xp_mult"] = tr.get("xp_mult", 1.0) * perks.get("xp_mult", 1.0)
        out["ryo_mult"] = perks.get("ryo_mult", 1.0)
        out["elem_bonus"] = perks.get("element_damage", {})
        out["shop_discount"] = perks.get("shop_discount", 0.0)
        out["affinity"] = [race["affinity"]] if race["affinity"] else []
        out["banned"] = race["banned"]
        return out

    def view(self, ch):
        d = self.derive(ch)
        return {**ch, "stats": d, "age": self.age(ch), "rank": self.rank(ch["level"]),
                "xp_next": self.xp_needed(ch["level"]), "max_hp": d["hp"], "max_chakra": d["chakra"]}

    def refresh(self, cid):
        """Lazy out-of-battle regeneration."""
        with self.g.db.tx() as db:
            ch = self.get(cid)
            now = self.g.now()
            if db.one("SELECT 1 x FROM battles WHERE char_id=? AND status='active'", (cid,)):
                db.run("UPDATE characters SET regen_ts=? WHERE id=?", (now, cid))
                return self.get(cid)
            d = self.derive(ch)
            dt = now - ch["regen_ts"]
            pct = self.g.cfg["regen"]["pct_per_min"] * d["regen_mult"] * dt / 60.0
            ah, ac = int(d["hp"] * pct), int(d["chakra"] * pct)
            if ah > 0 or ac > 0:
                db.run("UPDATE characters SET hp=MIN(?,hp+?),chakra=MIN(?,chakra+?),regen_ts=? WHERE id=?",
                       (d["hp"], ah, d["chakra"], ac, now, cid))
            return self.get(cid)

    # ---- progression --------------------------------------------------
    def add_xp(self, cid, amount, apply_mult=True):
        with self.g.db.tx() as db:
            ch = self.get(cid)
            if apply_mult: amount = int(amount * self.derive(ch)["xp_mult"])
            cap = self.g.cfg["level"]["cap"]
            lvl, xp, gained = ch["level"], ch["xp"] + amount, 0
            while lvl < cap and xp >= self.xp_needed(lvl):
                xp -= self.xp_needed(lvl); lvl += 1; gained += 1
            if lvl >= cap: xp = 0
            db.run("UPDATE characters SET level=?,xp=? WHERE id=?", (lvl, xp, cid))
            if gained:
                d = self.derive(self.get(cid))
                db.run("UPDATE characters SET hp=?,chakra=? WHERE id=?", (d["hp"], d["chakra"], cid))
                self.g.log.write(cid, "level_up", level=lvl)
            return {"xp": amount, "levels": gained, "level": lvl}

    def set_vitals(self, cid, hp, chakra):
        d = self.derive(self.get(cid))
        self.g.db.run("UPDATE characters SET hp=?,chakra=?,regen_ts=? WHERE id=?",
                      (max(0, min(d["hp"], hp)), max(0, min(d["chakra"], chakra)), self.g.now(), cid))
