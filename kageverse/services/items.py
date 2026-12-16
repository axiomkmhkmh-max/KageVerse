import math
from . import GameError

EQUIP_TYPES = ("weapon", "armor")

class ItemService:
    def __init__(self, g): self.g = g
    def d(self, item_id):
        it = self.g.content.items.get(item_id)
        if not it: raise GameError("unknown_item")
        return it
    def stackable(self, item_id): return self.d(item_id)["type"] not in EQUIP_TYPES

class InventoryService:
    def __init__(self, g): self.g = g

    def add(self, cid, item_id, qty=1):
        if qty <= 0: return
        db = self.g.db
        with db.tx():
            if self.g.items.stackable(item_id):
                row = db.one("SELECT id FROM inventory WHERE char_id=? AND item_id=? AND stack=1", (cid, item_id))
                if row: db.run("UPDATE inventory SET qty=qty+? WHERE id=?", (qty, row["id"]))
                else: db.run("INSERT INTO inventory(char_id,item_id,qty,stack) VALUES(?,?,?,1)", (cid, item_id, qty))
            else:
                for _ in range(qty):
                    db.run("INSERT INTO inventory(char_id,item_id,qty,stack) VALUES(?,?,1,0)", (cid, item_id))

    def remove(self, cid, item_id, qty=1):
        """Atomic removal of stackable items; raises if not enough."""
        db = self.g.db
        with db.tx():
            cur = db.run("UPDATE inventory SET qty=qty-? WHERE char_id=? AND item_id=? AND stack=1 AND qty>=?",
                         (qty, cid, item_id, qty))
            if cur.rowcount != 1: raise GameError("not_enough_items", item=item_id)
            db.run("DELETE FROM inventory WHERE char_id=? AND item_id=? AND qty=0", (cid, item_id))

    def count(self, cid, item_id):
        r = self.g.db.one("SELECT COALESCE(SUM(qty),0) n FROM inventory WHERE char_id=? AND item_id=?", (cid, item_id))
        return r["n"]

    def list(self, cid):
        order = {"weapon": 0, "armor": 1, "consumable": 2, "scroll": 3, "upgrade": 4, "material": 5, "rare": 6}
        rows = self.g.db.all("SELECT * FROM inventory WHERE char_id=?", (cid,))
        its = self.g.content.items
        rows.sort(key=lambda r: (order.get(its[r["item_id"]]["type"], 9), -r["equipped"], r["item_id"], r["id"]))
        return rows

    def row(self, cid, inv_id):
        r = self.g.db.one("SELECT * FROM inventory WHERE id=? AND char_id=?", (inv_id, cid))
        if not r: raise GameError("item_not_found")
        return r

    def equipped(self, cid): return self.g.db.all("SELECT * FROM inventory WHERE char_id=? AND equipped=1", (cid,))

    def equip(self, cid, inv_id):
        with self.g.db.tx() as db:
            r = self.row(cid, inv_id); it = self.g.items.d(r["item_id"])
            if it["type"] not in EQUIP_TYPES: raise GameError("not_equippable")
            ch = self.g.chars.get(cid)
            if ch["level"] < it["min_level"]: raise GameError("level_too_low", level=it["min_level"])
            for o in db.all("SELECT id,item_id FROM inventory WHERE char_id=? AND equipped=1", (cid,)):
                if self.g.content.items[o["item_id"]]["slot"] == it["slot"]:
                    db.run("UPDATE inventory SET equipped=0 WHERE id=?", (o["id"],))
            db.run("UPDATE inventory SET equipped=1 WHERE id=?", (inv_id,))

    def unequip(self, cid, inv_id):
        r = self.row(cid, inv_id)
        self.g.db.run("UPDATE inventory SET equipped=0 WHERE id=?", (r["id"],))

    def consumable_effect(self, cid, item_id):
        """Returns (hp, chakra) amounts that using the item restores for this character."""
        it = self.g.items.d(item_id)
        if it["type"] != "consumable": raise GameError("not_usable")
        d = self.g.chars.derive(self.g.chars.get(cid)); e = it["effect"]
        return (int(e.get("hp", 0) + e.get("hp_pct", 0) * d["hp"]), int(e.get("chakra", 0) + e.get("chakra_pct", 0) * d["chakra"]))

    def use(self, cid, inv_id):
        """Out-of-battle use of a consumable or scroll. Atomic."""
        with self.g.db.tx() as db:
            if db.one("SELECT 1 x FROM battles WHERE char_id=? AND status='active'", (cid,)): raise GameError("in_battle")
            r = self.row(cid, inv_id); it = self.g.items.d(r["item_id"])
            if it["type"] == "consumable":
                ch = self.g.chars.refresh(cid)
                dh, dc = self.consumable_effect(cid, it["id"])
                d = self.g.chars.derive(ch)
                if (dh == 0 or ch["hp"] >= d["hp"]) and (dc == 0 or ch["chakra"] >= d["chakra"]): raise GameError("already_full")
                self.remove(cid, it["id"], 1)
                self.g.chars.set_vitals(cid, ch["hp"] + dh, ch["chakra"] + dc)
                self.g.log.write(cid, "use_item", item=it["id"])
                return {"kind": "consumable", "hp": dh, "chakra": dc}
            if it["type"] == "scroll":
                self.remove(cid, it["id"], 1)
                self.g.jutsu.learn(cid, it["effect"]["learn_jutsu"], via="scroll")
                self.g.log.write(cid, "use_scroll", item=it["id"])
                return {"kind": "scroll", "jutsu": it["effect"]["learn_jutsu"]}
            raise GameError("not_usable")

    def upgrade_info(self, row):
        u = self.g.cfg["upgrade"]
        if row["upgrade"] >= u["max"]: return None
        return u["levels"][row["upgrade"]]

    def upgrade(self, cid, inv_id):
        with self.g.db.tx():
            r = self.row(cid, inv_id); it = self.g.items.d(r["item_id"])
            if it["type"] not in EQUIP_TYPES: raise GameError("not_equippable")
            step = self.upgrade_info(r)
            if not step: raise GameError("max_upgrade")
            self.g.economy.spend(cid, step["ryo"], "upgrade")
            for m, q in step["mats"].items(): self.remove(cid, m, q)
            ok = self.g.rng.random() < step["chance"]
            if ok: self.g.db.run("UPDATE inventory SET upgrade=upgrade+1 WHERE id=?", (inv_id,))
            self.g.log.write(cid, "upgrade", inv=inv_id, ok=ok, to=r["upgrade"] + (1 if ok else 0))
            return {"success": ok, "level": r["upgrade"] + (1 if ok else 0)}

class EconomyService:
    def __init__(self, g): self.g = g

    def spend(self, cid, amount, reason):
        if amount < 0: raise GameError("bad_amount")
        cur = self.g.db.run("UPDATE characters SET ryo=ryo-? WHERE id=? AND ryo>=?", (amount, cid, amount))
        if cur.rowcount != 1: raise GameError("not_enough_ryo", need=amount)
        self.g.log.write(cid, "spend", amount=amount, reason=reason)

    def earn(self, cid, amount, reason):
        if amount < 0: raise GameError("bad_amount")
        cap = self.g.cfg["economy"]["max_ryo"]
        self.g.db.run("UPDATE characters SET ryo=MIN(?,ryo+?) WHERE id=?", (cap, amount, cid))
        self.g.log.write(cid, "earn", amount=amount, reason=reason)

    def price(self, cid, item_id):
        it = self.g.items.d(item_id)
        if not it["shop"]: raise GameError("not_for_sale")
        disc = self.g.chars.derive(self.g.chars.get(cid))["shop_discount"]
        return int(math.ceil(it["shop"] * (1 - disc)))

    def shop_list(self):
        return [i for i in self.g.content.items.values() if i["shop"]]

    def sell_value(self, item_id):
        it = self.g.items.d(item_id)
        return int(it["value"] * self.g.cfg["economy"]["sell_ratio"])  # always below buy price: no arbitrage

    def buy(self, cid, item_id, qty=1):
        if not (1 <= qty <= self.g.cfg["economy"]["max_buy_qty"]): raise GameError("bad_amount")
        with self.g.db.tx():
            self.spend(cid, self.price(cid, item_id) * qty, "buy:" + item_id)
            self.g.inventory.add(cid, item_id, qty)
            return self.price(cid, item_id) * qty

    def sell(self, cid, inv_id, qty=1):
        with self.g.db.tx() as db:
            r = self.g.inventory.row(cid, inv_id)
            if r["equipped"]: raise GameError("item_equipped")
            if qty < 1 or qty > r["qty"]: raise GameError("bad_amount")
            val = self.sell_value(r["item_id"])
            if val <= 0: raise GameError("not_sellable")
            cur = db.run("UPDATE inventory SET qty=qty-? WHERE id=? AND qty>=? AND equipped=0", (qty, inv_id, qty))
            if cur.rowcount != 1: raise GameError("bad_amount")
            db.run("DELETE FROM inventory WHERE id=? AND qty=0", (inv_id,))
            self.earn(cid, val * qty, "sell:" + r["item_id"])
            return val * qty

    def grant(self, cid, ryo=0, xp=0, items=None, jutsu=None, source=""):
        """Single entry point for all rewards (missions, bosses). Applies village/race perks."""
        with self.g.db.tx():
            d = self.g.chars.derive(self.g.chars.get(cid))
            ryo = int(ryo * d["ryo_mult"])
            if ryo: self.earn(cid, ryo, source)
            lv = self.g.chars.add_xp(cid, xp) if xp else {"xp": 0, "levels": 0, "level": self.g.chars.get(cid)["level"]}
            for it, q in (items or {}).items(): self.g.inventory.add(cid, it, q)
            learned = [j for j in (jutsu or []) if self.g.jutsu.grant(cid, j)]
            return {"ryo": ryo, "xp": lv["xp"], "levels": lv["levels"], "level": lv["level"],
                    "items": dict(items or {}), "jutsu": learned}

class JutsuService:
    def __init__(self, g): self.g = g

    def d(self, jid):
        j = self.g.content.jutsu.get(jid)
        if not j: raise GameError("unknown_jutsu")
        return j

    def learned(self, cid):
        return [r["jutsu_id"] for r in self.g.db.all("SELECT jutsu_id FROM char_jutsu WHERE char_id=? ORDER BY learned_at,jutsu_id", (cid,))]

    def starter_for(self, ch):
        race = self.g.content.races[ch["race_id"]]
        order = self.g.cfg["start"]["element_order"]
        els = ([race["affinity"]] if race["affinity"] else []) + order
        for el in els:
            if el in race["banned"]: continue
            for j in self.g.content.jutsu.values():
                if j["element"] == el and j["min_level"] == 1 and j["learn"].get("trainer") == 0: return j["id"]

    def grant(self, cid, jid, silent=False):
        """Gives a jutsu directly (missions/start). Respects racial bans. Returns True if newly learned."""
        j = self.d(jid); ch = self.g.chars.get(cid)
        if j["element"] in self.g.content.races[ch["race_id"]]["banned"]: return False
        cur = self.g.db.run("INSERT OR IGNORE INTO char_jutsu(char_id,jutsu_id,learned_at) VALUES(?,?,?)", (cid, jid, self.g.now()))
        if cur.rowcount and not silent: self.g.log.write(cid, "learn_jutsu", jutsu=jid, via="grant")
        return bool(cur.rowcount)

    def check(self, ch, jid):
        j = self.d(jid)
        if j["element"] in self.g.content.races[ch["race_id"]]["banned"]: return "race_banned"
        if ch["level"] < j["min_level"]: return "level_too_low"
        if j["min_age"] and self.g.chars.age(ch) < j["min_age"]: return "age_too_low"
        return None

    def learn(self, cid, jid, via="trainer"):
        with self.g.db.tx() as db:
            ch = self.g.chars.get(cid); j = self.d(jid)
            if db.one("SELECT 1 x FROM char_jutsu WHERE char_id=? AND jutsu_id=?", (cid, jid)): raise GameError("already_learned")
            err = self.check(ch, jid)
            if err: raise GameError(err, level=j["min_level"], age=j["min_age"])
            if via == "trainer":
                cost = j["learn"].get("trainer")
                if cost is None: raise GameError("needs_scroll")
                if cost: self.g.economy.spend(cid, cost, "learn:" + jid)
            elif via == "scroll":
                if "scroll" not in j["learn"]: raise GameError("not_usable")
            db.run("INSERT INTO char_jutsu(char_id,jutsu_id,learned_at) VALUES(?,?,?)", (cid, jid, self.g.now()))
            self.g.log.write(cid, "learn_jutsu", jutsu=jid, via=via)

    def learnable(self, cid):
        """Trainer jutsu not yet learned, with a reason if currently blocked."""
        ch = self.g.chars.get(cid); known = set(self.learned(cid)); out = []
        for j in self.g.content.jutsu.values():
            if j["id"] in known or j["learn"].get("trainer") is None: continue
            if j["element"] in self.g.content.races[ch["race_id"]]["banned"]: continue
            out.append((j, self.check(ch, j["id"])))
        return sorted(out, key=lambda t: (t[0]["min_level"], t[0]["id"]))
