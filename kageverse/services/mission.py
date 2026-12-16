from . import GameError

class MissionService:
    def __init__(self, g): self.g = g
    def d(self, mid):
        m = self.g.content.missions.get(mid)
        if not m: raise GameError("unknown_mission")
        return m
    def _scale(self, minutes): return int(minutes * 60 * self.g.cfg["time_scale"])

    def visible(self, ch):
        return [m for m in self.g.content.missions.values() if not m["village"] or m["village"] == ch["village_id"]]

    def status(self, cid, mid):
        """Returns dict(state=available|active|ready|cooldown|done|locked, secs, reason)."""
        m = self.d(mid); ch = self.g.chars.get(cid); now = self.g.now()
        row = self.g.db.one("SELECT * FROM missions_state WHERE char_id=? AND mission_id=?", (cid, mid))
        if row and row["status"] == "active":
            if now >= row["ready_at"]: return {"state": "ready"}
            return {"state": "active", "secs": row["ready_at"] - now}
        if row and m["once"] and row["completed"] > 0: return {"state": "done"}
        if ch["level"] < m["level_req"]: return {"state": "locked", "reason": "level_too_low", "level": m["level_req"]}
        cd = self.g.db.one("SELECT until FROM cooldowns WHERE char_id=? AND key=?", (cid, "ms:" + mid))
        if cd and cd["until"] > now: return {"state": "cooldown", "secs": cd["until"] - now}
        return {"state": "available"}

    def active_mission(self, cid):
        r = self.g.db.one("SELECT mission_id FROM missions_state WHERE char_id=? AND status='active'", (cid,))
        return r["mission_id"] if r else None

    def start(self, cid, mid):
        with self.g.db.tx() as db:
            m = self.d(mid); ch = self.g.chars.get(cid)
            if m["village"] and m["village"] != ch["village_id"]: raise GameError("wrong_village")
            if self.active_mission(cid): raise GameError("mission_active")
            s = self.status(cid, mid)
            if s["state"] == "locked": raise GameError(s["reason"], level=s["level"])
            if s["state"] != "available": raise GameError("mission_" + s["state"])
            now = self.g.now()
            db.run("INSERT INTO missions_state(char_id,mission_id,status,started_at,ready_at) VALUES(?,?,'active',?,?) "
                   "ON CONFLICT(char_id,mission_id) DO UPDATE SET status='active',started_at=excluded.started_at,ready_at=excluded.ready_at",
                   (cid, mid, now, now + self._scale(m["duration_min"])))
            self.g.log.write(cid, "mission_start", mission=mid)

    def claim(self, cid, mid):
        with self.g.db.tx() as db:
            m = self.d(mid)
            s = self.status(cid, mid)
            if s["state"] == "active": raise GameError("mission_not_ready", secs=s["secs"])
            if s["state"] != "ready": raise GameError("mission_not_active")
            cur = db.run("UPDATE missions_state SET status='idle',completed=completed+1 WHERE char_id=? AND mission_id=? AND status='active'", (cid, mid))
            if cur.rowcount != 1: raise GameError("mission_not_active")   # double-claim guard
            db.run("INSERT OR REPLACE INTO cooldowns(char_id,key,until) VALUES(?,?,?)",
                   (cid, "ms:" + mid, self.g.now() + self._scale(m["cooldown_min"])))
            r = m["reward"]
            res = self.g.economy.grant(cid, r["ryo"], r["xp"], r["items"], r["jutsu"], source="mission:" + mid)
            self.g.log.write(cid, "mission_claim", mission=mid, reward=res)
            return res
