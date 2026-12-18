from . import GameError

class ReqService:
    """Generic requirement checker/consumer shared by eyes, beasts, bands, defection, endgame...
    A requirement is a dict: level, age, ryo, items{id:qty}, jutsu[ids], missions[ids],
    and (phase 4) race, fruit (heartwood fruits eaten), ripple (bool), tenfold (bool)."""
    def __init__(self, g): self.g = g

    def unmet(self, cid, req):
        g = self.g; ch = g.chars.get(cid); out = []
        if req.get("race") and ch["race_id"] != req["race"]: out.append(("need_race", {}))
        if ch["level"] < req.get("level", 0): out.append(("level_too_low", {"level": req["level"]}))
        if req.get("age") and g.chars.age(ch) < req["age"]: out.append(("age_too_low", {"age": req["age"]}))
        if ch["ryo"] < req.get("ryo", 0): out.append(("not_enough_ryo", {"need": req["ryo"]}))
        for it, q in req.get("items", {}).items():
            if g.inventory.count(cid, it) < q: out.append(("not_enough_items", {"item": it, "need": q}))
        known = set(g.jutsu.learned(cid))
        for j in req.get("jutsu", []):
            if j not in known: out.append(("need_jutsu", {"jutsu": j}))
        for m in req.get("missions", []):
            r = g.db.one("SELECT completed FROM missions_state WHERE char_id=? AND mission_id=?", (cid, m))
            if not r or r["completed"] < 1: out.append(("need_mission", {"mission": m}))
        if req.get("fruit") and g.endgame.fruit_count(cid) < req["fruit"]: out.append(("need_fruit", {"need": req["fruit"]}))
        if req.get("ripple") and not g.endgame.has(cid, "ripple"): out.append(("need_ripple", {}))
        if req.get("tenfold") and not g.tenfold.host(cid): out.append(("need_tenfold", {}))
        return out

    def check(self, cid, req):
        u = self.unmet(cid, req)
        if u: raise GameError(u[0][0], **u[0][1])

    def consume(self, cid, req, reason):
        """Pays ryo + items. Count-type requirements (fruit, ripple, tenfold, race...) are checked, never consumed."""
        with self.g.db.tx():
            if req.get("ryo"): self.g.economy.spend(cid, req["ryo"], reason)
            for it, q in req.get("items", {}).items(): self.g.inventory.remove(cid, it, q)
