from . import GameError

class ReqService:
    """Generic requirement checker/consumer shared by eyes, beasts, bands, defection...
    A requirement is a dict: level, age, ryo, items{id:qty}, jutsu[ids], missions[ids]."""
    def __init__(self, g): self.g = g

    def unmet(self, cid, req):
        g = self.g; ch = g.chars.get(cid); out = []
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
        return out

    def check(self, cid, req):
        u = self.unmet(cid, req)
        if u: raise GameError(u[0][0], **u[0][1])

    def consume(self, cid, req, reason):
        with self.g.db.tx():
            if req.get("ryo"): self.g.economy.spend(cid, req["ryo"], reason)
            for it, q in req.get("items", {}).items(): self.g.inventory.remove(cid, it, q)
