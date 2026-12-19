import random
from kageverse.game import Game

class Clock:
    def __init__(self, t=1_800_000_000): self.t = t
    def __call__(self): return self.t
    def advance(self, s): self.t += s

def make_game(seed=1, clock=None):
    clock = clock or Clock()
    g = Game(now=clock, rng=random.Random(seed))
    g.cfg["name_rules"]["min"] = 1            # many tests use 1-2 letter names; production keeps 3..16
    return g, clock

def finish_task(g, cid, mid):
    """Completes the running mission's task (missions need real work, not just time)."""
    task = g.content.missions[mid].get("task")
    if task: g.db.run("UPDATE missions_state SET progress=? WHERE char_id=? AND mission_id=? AND status='active'", (task["n"], cid, mid))

def make_char(g, uid=1, name="Tester", race=None, village=None):
    """Creates an active character; optionally force race/village by editing the rolled result (test only)."""
    g.players.ensure(uid, "u%d" % uid)
    g.chars.create(uid, name)
    g.chars.roll_race(uid); g.chars.roll_village(uid)
    ch = g.chars.by_user(uid)
    if race or village:
        with g.db.tx() as db:
            if race: db.run("UPDATE characters SET race_id=? WHERE id=?", (race, ch["id"]))
            if village: db.run("UPDATE characters SET village_id=? WHERE id=?", (village, ch["id"]))
        g.chars.set_vitals(ch["id"], 9999, 9999)
    return g.chars.get(ch["id"])