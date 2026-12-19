import json, logging
from . import GameError

_log = logging.getLogger("kageverse")

class LogService:
    def __init__(self, g): self.g = g
    def write(self, char_id, action, **detail):
        self.g.db.run("INSERT INTO logs(ts,char_id,action,detail) VALUES(?,?,?,?)",
                      (self.g.now(), char_id, action, json.dumps(detail, ensure_ascii=False)))
        q = getattr(self.g, "quests", None)
        if q is not None and action in q.EVENTS:
            try: q.on_event(char_id, action, detail)          # quests + mission tasks must never break the action that triggered them
            except Exception: _log.exception("quest event failed: %s", action)

class PlayerService:
    def __init__(self, g): self.g = g
    def ensure(self, user_id, username=None):
        with self.g.db.tx() as db:
            u = db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
            if not u:
                db.run("INSERT INTO users(user_id,username,lang,created_at) VALUES(?,?,?,?)",
                       (user_id, username, self.g.cfg["default_lang"], self.g.now()))
                u = db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
            elif username and u["username"] != username:
                db.run("UPDATE users SET username=? WHERE user_id=?", (username, user_id))
            if u["is_banned"]: raise GameError("banned")
            return u
    def get(self, user_id): return self.g.db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
    def set_state(self, user_id, state, data=None):
        self.g.db.run("UPDATE users SET state=?,state_data=? WHERE user_id=?",
                      (state, json.dumps(data) if data is not None else None, user_id))
    def set_lang(self, user_id, lang):
        if lang not in self.g.cfg["languages"]: raise GameError("bad_lang")
        self.g.db.run("UPDATE users SET lang=? WHERE user_id=?", (lang, user_id))
