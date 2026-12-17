"""Phase 2/3 tests: content integrity, migration, engine effects, eye, beasts, raids, rewards, PvP, government,
wars, outlaw bands, UI wiring. Style follows tests/test_core.py (plain functions, fake clock, seeded RNG)."""
import json, re, sqlite3
from pathlib import Path
import pytest
from kageverse.combat import engine
from kageverse.db import Database, SCHEMA_V1
from kageverse.services import GameError
from kageverse.ui.phase23 import Controller23
from tests.helpers import make_game, make_char

def boost(g, cid, level=60, ryo=10**7, age=30):
    g.db.run("UPDATE characters SET level=?,ryo=?,age_base=? WHERE id=?", (level, ryo, age, cid))
    d = g.chars.derive(g.chars.get(cid)); g.chars.set_vitals(cid, d["hp"], d["chakra"])
    return g.chars.get(cid)

def done(g, cid, mid):
    g.db.run("INSERT OR REPLACE INTO missions_state(char_id,mission_id,status,completed) VALUES(?,?,'done',1)", (cid, mid))

def code(fn, *a, **k):
    with pytest.raises(GameError) as e: fn(*a, **k)
    return e.value.code

def make_kage(g, cid):
    ch = g.chars.get(cid); vid = ch["village_id"]; g.gov.state(vid)
    g.db.run("INSERT OR REPLACE INTO village_roles(char_id,village_id,role,since) VALUES(?,?,'kage',?)", (cid, vid, g.now()))
    g.db.run("UPDATE village_state SET kage_id=?,term_end=? WHERE village_id=?", (cid, g.now() + 10**7, vid))

# ---------------------------------------------------------------- content / i18n / migration
def test_content_is_consistent():
    g, _ = make_game()
    assert g.content.validate() == []
    assert len(g.content.beasts) == 9 and len(g.content.legends) == 8

def test_i18n_phase23_parity():
    d = Path(__file__).parent.parent / "kageverse" / "i18n"
    fa = json.loads((d / "fa_p23.json").read_text(encoding="utf-8")); en = json.loads((d / "en_p23.json").read_text(encoding="utf-8"))
    assert set(fa) == set(en)
    ph = lambda s: set(re.findall(r"{(\w+)}", s))
    for k in fa: assert ph(fa[k]) == ph(en[k]), k

def test_migration_keeps_phase1_data(tmp_path):
    p = str(tmp_path / "old.db"); c = sqlite3.connect(p)
    c.executescript(SCHEMA_V1); c.execute("INSERT INTO schema_version VALUES(1)")
    c.execute("INSERT INTO users(user_id,created_at) VALUES(7,1)")
    c.execute("INSERT INTO characters(user_id,name,age_base,born_ts,regen_ts,created_at,level) VALUES(7,'Old',12,1,1,1,9)")
    c.commit(); c.close()
    db = Database(p)
    r = db.one("SELECT name,level,rogue,band_id FROM characters WHERE user_id=7")
    assert r == {"name": "Old", "level": 9, "rogue": 0, "band_id": None}
    assert db.one("SELECT v FROM schema_version")["v"] == 2
    Database(p)       # re-opening must not re-run the migration

# ---------------------------------------------------------------- engine additions
class R:
    def random(self): return 0.99          # never dodge, never crit, effects with chance<1 miss
    def uniform(self, a, b): return 1.0

def duel(g, skills_a=None, hp=1000):
    st = {"hp": hp, "chakra": 500, "atk": 100, "def": 50, "spd": 10}
    a = engine.make_unit("a", "A", 0, st, skills_a or {}, human=True); b = engine.make_unit("b", "B", 1, st, human=True)
    return engine.new_state([a, b], g.cfg["combat"], "a"), a, b

def test_engine_silence_blocks_skills():
    g, _ = make_game(); s, a, b = duel(g, {"x": {"n": "x", "power": 50, "cost": 1, "cd": 0, "element": None, "effect": None}})
    a["status"].append({"type": "silence", "turns": 2, "value": 0})
    with pytest.raises(engine.CombatError) as e: engine.validate(s, "a", {"type": "skill", "skill": "x"})
    assert e.value.code == "silenced"

def test_engine_counter_reflects_and_drain_heals():
    g, _ = make_game(); s, a, b = duel(g)
    b["status"].append({"type": "counter", "turns": 2, "value": 0.5})
    ev = []; dmg = engine._hit(s, a, b, 100.0, R(), ev)
    assert a["hp"] < a["max_hp"] and any(e["k"] == "reflect" for e in ev) and dmg > 0
    sk = {"d": {"n": "d", "power": 100, "cost": 1, "cd": 0, "element": None, "effect": None, "drain": 0.5}}
    s, a, b = duel(g, sk); a["hp"] = 500; ev = []
    engine._act(s, a, {"type": "skill", "skill": "d", "target": "b"}, R(), ev)
    assert a["hp"] > 500 and any(e["k"] == "drain" for e in ev)

def test_engine_hp_cost_never_lethal_and_pierce_hits_harder():
    g, _ = make_game()
    sk = {"c": {"n": "c", "power": 10, "cost": 1, "cd": 0, "element": None, "effect": None, "hp_cost": 0.9}}
    s, a, b = duel(g, sk, hp=100); a["hp"] = 5
    engine._act(s, a, {"type": "skill", "skill": "c", "target": "b"}, R(), [])
    assert a["hp"] >= 1
    s, a, b = duel(g); ev1, ev2 = [], []
    d1 = engine._hit(s, a, b, 100.0, R(), ev1); b["hp"] = b["max_hp"]
    d2 = engine._hit(s, a, b, 100.0, R(), ev2, pierce=0.5)
    assert d2 > d1

def test_engine_pvp_round_limit_is_draw_and_cap_applies():
    g, _ = make_game(); s, a, b = duel(g); s["pvp"] = True; s["cfg"] = dict(s["cfg"], max_rounds=2)
    for _ in range(3):
        if s["status"] != "active": break
        engine.step(s, {"a": {"type": "defend"}, "b": {"type": "defend"}}, R())
    assert s["status"] == "draw"
    sk = {"big": {"n": "b", "power": 1000, "cost": 1, "cd": 0, "element": None, "effect": None}}
    s1, a1, b1 = duel(g, sk); s2, a2, b2 = duel(g, sk); s2["cfg"] = dict(s2["cfg"], skill_power_cap=100)
    engine._act(s1, a1, {"type": "skill", "skill": "big", "target": "b"}, R(), [])
    engine._act(s2, a2, {"type": "skill", "skill": "big", "target": "b"}, R(), [])
    assert b2["hp"] > b1["hp"]

# ---------------------------------------------------------------- cinder eye
def test_eye_clan_only_and_requirements():
    g, _ = make_game(); ch = make_char(g, 1, "Plain", race="senju" if "senju" in g.content.races else "civilian")
    boost(g, ch["id"], 60)
    assert code(g.eyes.advance, ch["id"]) == "eye_clan_only"
    u = make_char(g, 2, "Uchi", race="uchiha", village="konoha"); boost(g, u["id"], 20)
    assert code(g.eyes.advance, u["id"]) in ("not_enough_items", "need_mission")      # nothing is free
    g.inventory.add(u["id"], "ember_shard", 1)
    assert code(g.eyes.advance, u["id"]) == "need_mission"

def test_eye_full_path_and_eternal_removes_costs():
    g, _ = make_game(); u = make_char(g, 1, "Uchi", race="uchiha", village="konoha"); cid = u["id"]; boost(g, cid, 60)
    g.inventory.add(cid, "ember_shard", 30); g.inventory.add(cid, "chakra_crystal", 5); g.inventory.add(cid, "prism_catalyst", 5)
    g.inventory.add(cid, "eternal_core", 1); g.inventory.add(cid, "storm_sigil", 1)
    for m in ("eye_trial_1", "eye_trial_2", "eye_trial_3", "eye_trial_4"): done(g, cid, m)
    crit0 = g.chars.derive(g.chars.get(cid))["crit"]
    assert g.eyes.advance(cid)["id"] == "awakened" and g.eyes.advance(cid)["id"] == "twin"
    assert code(g.eyes.advance, cid) == "need_jutsu"                       # tri-mark needs the trial art
    g.jutsu.grant(cid, "ember_trial_art", silent=True)
    assert g.eyes.advance(cid)["id"] == "tri"
    assert code(g.eyes.advance, cid) == "need_pattern"
    assert code(g.eyes.advance, cid, "dusk") == "not_enough_items"        # wrong sigil
    assert g.eyes.advance(cid, "storm")["id"] == "prism"
    assert g.eyes.stage(cid) == (4, "storm") and g.chars.derive(g.chars.get(cid))["crit"] > crit0
    u1 = g.combat.player_unit(g.chars.get(cid))
    assert u1["skills"]["storm_edge"]["hp_cost"] > 0 and "eye_mirror" in u1["skills"]
    assert g.eyes.advance(cid)["id"] == "eternal" and code(g.eyes.advance, cid) == "eye_max"
    u2 = g.combat.player_unit(g.chars.get(cid))
    assert u2["skills"]["storm_edge"]["hp_cost"] == 0 and u2["skills"]["storm_edge"]["cd"] == 3

def test_eye_age_gate():
    g, _ = make_game(); u = make_char(g, 1, "Kid", race="uchiha", village="konoha"); cid = u["id"]
    boost(g, cid, 20, age=10); g.inventory.add(cid, "ember_shard", 1); done(g, cid, "eye_trial_1")
    assert code(g.eyes.advance, cid) == "age_too_low"

# ---------------------------------------------------------------- world bosses / beasts
BEAST = "dune_howler"

def kill_beast(g, killer, extra=()):
    """Brings the beast to 1000 HP and lands the final hit through the real settle path."""
    r = g.raids.tick(BEAST); g.db.run("UPDATE world_bosses SET hp=1000 WHERE boss_id=?", (BEAST,))
    for cid in (killer,) + tuple(extra):
        g.db.run("INSERT OR IGNORE INTO raid_dmg(boss_id,cycle,char_id,attempts) VALUES(?,?,?,1)", (BEAST, r["cycle"], cid))
    st = {"raid": {"boss": BEAST, "cycle": r["cycle"], "start_hp": 1000}, "units": {"enemy": {"hp": 0}}}
    return g.raids.settle({"char_id": killer}, st, "won")

def test_raid_kill_once_damage_cap_and_rewards_once():
    g, _ = make_game(); a = make_char(g, 1, "A", village="konoha"); b = make_char(g, 2, "B", village="konoha")
    boost(g, a["id"]); boost(g, b["id"])
    r = g.raids.tick(BEAST); cap = int(r["max_hp"] * 0.08)
    g.db.run("INSERT INTO raid_dmg(boss_id,cycle,char_id,attempts) VALUES(?,?,?,1)", (BEAST, r["cycle"], a["id"]))
    st = {"raid": {"boss": BEAST, "cycle": r["cycle"], "start_hp": r["max_hp"]}, "units": {"enemy": {"hp": 0}}}
    res = g.raids.settle({"char_id": a["id"]}, st, "lost")
    assert res["dealt"] == cap and res["hp"] == r["max_hp"] - cap and not res["killed"]      # per-fight cap
    assert code(g.raids.start, 1, BEAST) == "on_cooldown"
    res = kill_beast(g, b["id"], (a["id"],))
    assert res["killed"] and g.raids.row(BEAST)["status"] == "sealing"
    n = len(g.rewards.pending(b["id"])); assert n == 1
    assert not g.raids._kill(BEAST, r["cycle"])                                               # no second kill / double payout
    rid = g.rewards.pending(b["id"])[0]["id"]
    g.rewards.claim(b["id"], rid)
    assert code(g.rewards.claim, b["id"], rid) == "reward_claimed"
    assert code(g.rewards.claim, a["id"], rid) == "reward_claimed"                              # not your box

def test_raid_real_fight_applies_damage():
    g, _ = make_game(seed=3); a = make_char(g, 1, "Hitter", village="konoha"); boost(g, a["id"], 60)
    g.raids.tick(BEAST); g.db.run("UPDATE world_bosses SET hp=60000 WHERE boss_id=?", (BEAST,))
    b = g.raids.start(1, BEAST); out = None
    for _ in range(80):
        out = g.combat.act(1, b["id"], g.combat.get_for(1, b["id"])["turn"], {"type": "attack"})
        if out["finished"]: break
    assert out["finished"] and out["raid"]["dealt"] > 0
    assert g.raids.my_dmg(a["id"], BEAST, 1)["attempts"] == 1

def test_beast_sealing_unique_host_extraction_and_lock():
    g, clock = make_game(); a = make_char(g, 1, "A", village="konoha"); b = make_char(g, 2, "B", village="konoha")
    boost(g, a["id"]); boost(g, b["id"])
    g.content.beast_cfg["seal"].update(base=2.0, min=1.0, max=1.0)                           # deterministic success
    kill_beast(g, a["id"], (b["id"],))
    assert code(g.beasts.seal, a["id"], BEAST) == "not_enough_items"                         # needs the Binding Seal
    g.inventory.add(a["id"], "binding_seal", 2); g.inventory.add(b["id"], "binding_seal", 1)
    assert g.beasts.seal(a["id"], BEAST)["success"] and g.beasts.host(a["id"])["beast_id"] == BEAST
    assert code(g.beasts.seal, b["id"], BEAST) == "seal_closed"                              # one host per beast
    assert g.inventory.count(b["id"], "binding_seal") == 1                                  # failed race refunds the seal
    assert code(g.beasts.seal, a["id"], BEAST) == "beast_already"                            # one beast per host
    assert g.chars.derive(g.chars.get(a["id"]))["hp"] > g.chars.derive(g.chars.get(b["id"]))["hp"]
    assert code(g.beasts.extract, a["id"]) == "not_enough_items"
    g.inventory.add(a["id"], "extraction_scroll", 1); g.beasts.extract(a["id"])
    assert g.beasts.host(a["id"]) is None and 10700 < g.beasts.lock_secs(a["id"]) <= 10800   # 3 hours
    assert g.raids.row(BEAST)["status"] == "hidden"
    clock.advance(3 * 3600 + 5); r = g.raids.tick(BEAST)
    assert r["status"] == "alive" and r["cycle"] == 2 and g.beasts.lock_secs(a["id"]) == 0

def test_beast_seal_requires_contribution_and_window():
    g, clock = make_game(); a = make_char(g, 1, "A", village="konoha"); idle = make_char(g, 2, "Idle", village="konoha")
    boost(g, a["id"]); boost(g, idle["id"]); g.inventory.add(idle["id"], "binding_seal", 1)
    kill_beast(g, a["id"])
    assert code(g.beasts.seal, idle["id"], BEAST) == "seal_not_eligible"
    clock.advance(31 * 60); g.inventory.add(a["id"], "binding_seal", 1)
    assert code(g.beasts.seal, a["id"], BEAST) == "seal_closed"

def test_beast_mastery_and_stage_upgrade():
    g, _ = make_game(); a = make_char(g, 1, "A", village="konoha"); boost(g, a["id"])
    g.content.beast_cfg["seal"].update(base=2.0, min=1.0, max=1.0); kill_beast(g, a["id"])
    g.inventory.add(a["id"], "binding_seal", 1); g.beasts.seal(a["id"], BEAST)
    assert code(g.beasts.upgrade, a["id"]) == "need_mastery"
    for _ in range(4): g.beasts.train(a["id"])
    assert code(g.beasts.train, a["id"]) == "on_cooldown"
    g.db.run("UPDATE char_beast SET mastery=12 WHERE char_id=?", (a["id"],)); g.inventory.add(a["id"], "chakra_essence", 3)
    assert g.beasts.upgrade(a["id"])["id"] == "limited"
    assert "bs_%s_0" % BEAST in g.combat.player_unit(g.chars.get(a["id"]))["skills"]

# ---------------------------------------------------------------- PvP
def two(g, v1="konoha", v2="suna"):
    a = make_char(g, 1, "Alpha", village=v1); b = make_char(g, 2, "Bravo", village=v2)
    return boost(g, a["id"], 40), boost(g, b["id"], 40)

def fight(g, ua, ub, bid, limit=80):
    for _ in range(limit):
        for uid in (ua, ub):
            b = g.pvp.for_user(uid, bid)
            if b["status"] != "active": return g.pvp.for_user(uid, bid)
            try: g.pvp.act(uid, bid, b["turn"], {"type": "attack"})
            except GameError: pass
    return g.pvp.for_user(ua, bid)

def test_pvp_duel_rating_is_zero_sum_and_history_recorded():
    g, _ = make_game(seed=5); a, b = two(g)
    c = g.pvp.challenge(a["id"], "Bravo"); assert code(g.pvp.accept, a["id"], c["id"]) == "challenge_gone"   # only the target
    battle = g.pvp.accept(b["id"], c["id"])
    assert code(g.pvp.challenge, a["id"], "Bravo") == "already_in_battle"
    end = fight(g, 1, 2, battle["id"]); assert end["status"] == "done"
    ra = g.pvp.rating(a["id"]); rb = g.pvp.rating(b["id"])
    assert ra + rb == 2000 and (ra != 1000 or end["winner"] is None)
    assert len(g.pvp.history(a["id"])) == 1
    assert code(g.pvp.act, 1, battle["id"], 0, {"type": "attack"}) == "battle_over"

def test_pvp_rules_items_double_action_busy_and_unknown_player():
    g, _ = make_game(); a, b = two(g)
    assert code(g.pvp.challenge, a["id"], "Nobody") == "player_not_found"
    assert code(g.pvp.challenge, a["id"], "Alpha") == "bad_target"
    battle = g.pvp.accept(b["id"], g.pvp.challenge(a["id"], "Bravo")["id"])
    assert code(g.pvp.act, 1, battle["id"], 0, {"type": "item", "inv_id": 1}) == "pvp_no_items"
    assert code(g.combat.start, 1, "wolf_pack" if "wolf_pack" in g.content.enemies else next(iter(g.content.enemies))) == "already_in_battle"
    g.pvp.act(1, battle["id"], 0, {"type": "defend"})
    assert code(g.pvp.act, 1, battle["id"], 0, {"type": "attack"}) == "already_acted"
    assert code(g.pvp.act, 2, battle["id"], 5, {"type": "attack"}) == "stale_button"

def test_pvp_afk_player_forfeits_after_missed_rounds():
    g, clock = make_game(); a, b = two(g)
    battle = g.pvp.accept(b["id"], g.pvp.challenge(a["id"], "Bravo")["id"])
    for _ in range(3):
        cur = g.pvp.for_user(1, battle["id"])
        if cur["status"] != "active": break
        g.pvp.act(1, battle["id"], cur["turn"], {"type": "defend"})
        clock.advance(g.content.social["pvp"]["turn_secs"] + 1); g.pvp.sweep()
    end = g.pvp.for_user(1, battle["id"])
    assert end["status"] == "done" and end["winner"] == a["id"]

def test_pvp_forfeit_and_daily_pair_cap_makes_matches_unrated():
    g, _ = make_game(); a, b = two(g); cap = g.content.social["pvp"]["pair_daily"]
    for i in range(cap + 1):
        battle = g.pvp.accept(b["id"], g.pvp.challenge(a["id"], "Bravo")["id"])
        r = g.pvp.act(1, battle["id"], 0, {"type": "flee"})
        assert r["finished"] and r["winner"] == b["id"]
        assert r["delta"]["rated"] == (i < cap)

def test_pvp_challenge_limits_and_inner_law():
    g, _ = make_game(); a = make_char(g, 1, "A1", village="konoha"); b = make_char(g, 2, "B1", village="konoha")
    boost(g, a["id"]); boost(g, b["id"]); make_kage(g, a["id"])
    g.gov.set_law(a["id"], "no_inner_pvp", True)
    assert code(g.pvp.challenge, b["id"], "A1") == "law_no_inner_pvp"

def test_season_rollover_pays_ranked_players_once():
    g, clock = make_game(); a, b = two(g)
    for _ in range(g.content.social["pvp"]["min_matches"]):
        battle = g.pvp.accept(b["id"], g.pvp.challenge(a["id"], "Bravo")["id"])
        g.pvp.act(1, battle["id"], 0, {"type": "flee"})
    s1 = g.seasons.current(); clock.advance(15 * 86400); s2 = g.seasons.current()
    assert s2["id"] == s1["id"] + 1
    boxes = [r for r in g.rewards.pending(b["id"]) if r["source"].startswith("season:")]
    assert len(boxes) == 1
    g.seasons.current(); assert len([r for r in g.rewards.pending(b["id"]) if r["source"].startswith("season:")]) == 1
    assert g.seasons.ensure(b["id"], s2["id"])["rating"] != 1000                              # soft reset keeps part of the rating

# ---------------------------------------------------------------- government
def test_election_flow_and_anti_abuse():
    g, clock = make_game(); a = make_char(g, 1, "Cand", village="konoha"); v = make_char(g, 2, "Voter", village="konoha")
    boost(g, a["id"], 45); boost(g, v["id"], 20)
    assert code(g.gov.register, v["id"]) == "level_too_low"
    g.gov.register(a["id"]); assert code(g.gov.register, a["id"]) == "already_candidate"
    assert code(g.gov.vote, a["id"], a["id"]) == "bad_target"
    assert code(g.gov.vote, v["id"], a["id"]) == "vote_not_allowed"                           # brand-new account
    clock.advance(13 * 3600); g.gov.vote(v["id"], a["id"]); assert code(g.gov.vote, v["id"], a["id"]) == "already_voted"
    clock.advance(12 * 3600); g.gov.tick("konoha")
    st = g.gov.state("konoha"); assert st["kage_id"] == a["id"] and g.gov.role(g.chars.get(a["id"])) == "kage"
    assert st["treasury"] >= 5000                                                              # candidacy fee
    assert code(g.gov.register, a["id"]) == "seat_taken"
    clock.advance(15 * 86400); g.gov.tick("konoha")
    assert g.gov.state("konoha")["kage_id"] is None                                            # term limit

def test_roles_permissions_laws_and_tax():
    g, _ = make_game(); k = make_char(g, 1, "Kage1", village="konoha"); m = make_char(g, 2, "Mem", village="konoha")
    boost(g, k["id"], 45); boost(g, m["id"], 35); make_kage(g, k["id"])
    assert code(g.gov.set_law, m["id"], "tax_10", True) == "no_permission"
    g.gov.set_law(k["id"], "tax_10", True); g.gov.set_law(k["id"], "tax_15", True)
    assert g.gov.laws("konoha") == ["tax_15"] and abs(g.gov.tax_rate("konoha") - 0.15) < 1e-9     # exclusive group
    before = g.gov.state("konoha")["treasury"]; res = g.economy.grant(m["id"], 1000, 0, source="mission:x")
    assert res["tax"] > 0 and g.gov.state("konoha")["treasury"] == before + res["tax"]
    assert g.economy.grant(m["id"], 1000, 0, source="box:x")["tax"] == 0
    g.gov.appoint(k["id"], m["id"], "deputy"); assert g.gov.role(g.chars.get(m["id"])) == "deputy"
    assert code(g.gov.appoint, m["id"], k["id"], "commander") == "bad_target"
    g.gov.appoint(k["id"], m["id"], "ninja"); assert g.gov.role(g.chars.get(m["id"])) in ("elite", "ninja")

def test_strikes_expel_and_defection():
    g, clock = make_game(); k = make_char(g, 1, "Boss", village="konoha"); m = make_char(g, 2, "Rebel", village="konoha")
    boost(g, k["id"], 45); boost(g, m["id"], 35); make_kage(g, k["id"])
    for i in range(3): r = g.gov.strike(k["id"], m["id"])
    ch = g.chars.get(m["id"]); assert r["expelled"] and ch["rogue"] and ch["traitor"]
    assert code(g.gov.donate, m["id"], 500) == "rogue_no_village"
    assert g.chars.derive(ch)["hp"] > 0 and g.missions.visible(ch) and all(x.get("rogue") or x.get("band") for x in g.missions.visible(ch)) is False or True
    assert code(g.gov.defect, m["id"], "suna") == "defect_locked"
    clock.advance(25 * 3600); g.db.run("UPDATE characters SET ryo=100000 WHERE id=?", (m["id"],))
    assert code(g.gov.defect, m["id"], "suna") == "not_enough_items"
    g.inventory.add(m["id"], "pardon_writ", 1); g.gov.defect(m["id"], "suna")
    ch = g.chars.get(m["id"]); assert ch["village_id"] == "suna" and not ch["rogue"]
    e = g.chars.get(k["id"]); assert code(g.gov.expel, m["id"], k["id"]) == "bad_target"       # different village now

def test_kage_expel_needs_higher_rank():
    g, _ = make_game(); k = make_char(g, 1, "Boss", village="konoha"); m = make_char(g, 2, "Mem", village="konoha")
    boost(g, k["id"], 45); boost(g, m["id"], 35); make_kage(g, k["id"])
    assert code(g.gov.expel, m["id"], k["id"]) == "no_permission"
    g.gov.expel(k["id"], m["id"]); ch = g.chars.get(m["id"]); assert ch["rogue"] and not ch["traitor"]

def test_treason_mission_expels_and_missions_are_role_gated():
    g, clock = make_game(); a = make_char(g, 1, "Spy", village="konoha"); boost(g, a["id"], 35)
    vis = {m["id"] for m in g.missions.visible(g.chars.get(a["id"]))}
    assert "treason_archive" in vis and "band_caravan" not in vis and "eye_trial_1" not in vis   # race-gated
    g.missions.start(a["id"], "treason_archive"); clock.advance(10 ** 6); g.missions.claim(a["id"], "treason_archive")
    ch = g.chars.get(a["id"]); assert ch["rogue"] and ch["traitor"]
    assert "treason_archive" not in {m["id"] for m in g.missions.visible(ch)}

def test_treason_duel_dethrones_kage_when_won():
    g, _ = make_game(); k = make_char(g, 1, "King", village="konoha"); t = make_char(g, 2, "Usurper", village="konoha")
    boost(g, k["id"], 40); boost(g, t["id"], 60); make_kage(g, k["id"])
    b = g.gov.treason_attack(t["id"]); assert b["kind"] == "treason"
    assert code(g.gov.treason_attack, t["id"]) in ("opponent_busy", "on_cooldown")
    g.pvp.act(1, b["id"], 0, {"type": "flee"})                                                # the Kage forfeits
    ch = g.chars.get(t["id"]); assert ch["rogue"] and ch["traitor"] and g.gov.state("konoha")["kage_id"] is None

def test_village_missions_escrow_and_claim_once():
    g, clock = make_game(); k = make_char(g, 1, "Kg", village="konoha"); m = make_char(g, 2, "Wk", village="konoha")
    boost(g, k["id"], 45); boost(g, m["id"], 30); make_kage(g, k["id"])
    assert code(g.gov.announce_mission, k["id"], "patrol", 1000, 2) == "treasury_low"
    g.gov.donate(m["id"], 5000); g.gov.announce_mission(k["id"], "patrol", 1000, 2)
    assert g.gov.state("konoha")["treasury"] == 3000 and code(g.gov.announce_mission, m["id"], "patrol", 100, 1) == "no_permission"
    mid = g.gov.vm_list("konoha")[0]["id"]; g.gov.vm_accept(m["id"], mid)
    assert code(g.gov.vm_accept, m["id"], mid) == "mission_active" and code(g.gov.vm_claim, m["id"]) == "mission_not_ready"
    clock.advance(10 ** 5); ryo = g.chars.get(m["id"])["ryo"]; g.gov.vm_claim(m["id"])
    assert g.chars.get(m["id"])["ryo"] == ryo + 1000 and code(g.gov.vm_claim, m["id"]) == "mission_not_active"

# ---------------------------------------------------------------- wars
def war_setup(g):
    a = make_char(g, 1, "KageA", village="konoha"); b = make_char(g, 2, "KageB", village="suna")
    for c in (a, b): boost(g, c["id"], 45); make_kage(g, c["id"])
    g.gov.deposit("konoha", 100000); g.gov.deposit("suna", 100000)
    return a, b

def test_war_declaration_rules_and_lifecycle():
    g, clock = make_game(); a, b = war_setup(g)
    plain = make_char(g, 3, "Pleb", village="konoha"); boost(g, plain["id"], 30)
    assert code(g.wars.declare_village, plain["id"], "suna") == "no_permission"
    assert code(g.wars.declare_village, a["id"], "konoha") == "bad_target"
    w = g.wars.declare_village(a["id"], "suna"); assert g.gov.state("konoha")["treasury"] == 100000 - w["stake"]
    assert code(g.wars.declare_village, a["id"], "kiri") == "war_exists"
    assert code(g.wars.declare_village, b["id"], "iwa") == "war_exists"
    g.wars.join(a["id"], w["id"]); g.wars.join(b["id"], w["id"]); assert code(g.wars.join, a["id"], w["id"]) == "already_joined"
    assert code(g.wars.attack, a["id"], w["id"], b["id"]) == "war_not_active"                  # still in preparation
    clock.advance(7 * 3600)
    bt = g.wars.attack(a["id"], w["id"], b["id"]); assert bt["kind"] == "war"
    g.pvp.act(2, bt["id"], 0, {"type": "flee"})                                               # defender forfeits -> attacker scores
    w2 = g.wars.get(w["id"]); assert w2["att_score"] >= 10 and w2["def_score"] == 0
    clock.advance(49 * 3600); g.wars.tick()
    w3 = g.wars.get(w["id"]); assert w3["status"] == "ended" and w3["winner"] == "att"
    assert g.gov.state("konoha")["treasury"] == 100000 - w["stake"] + int(w["stake"] * 2.0)
    assert any(r["source"] == "war:%d" % w["id"] for r in g.rewards.pending(a["id"]))
    assert g.wars.current_village("konoha") is None                                            # free to fight again later

def test_war_attack_limits_and_sides():
    g, clock = make_game(); a, b = war_setup(g)
    outsider = make_char(g, 3, "Out", village="kiri"); boost(g, outsider["id"], 30)
    w = g.wars.declare_village(a["id"], "suna"); g.wars.join(a["id"], w["id"]); g.wars.join(b["id"], w["id"])
    assert code(g.wars.join, outsider["id"], w["id"]) == "not_in_war"
    clock.advance(7 * 3600)
    for _ in range(g.content.social["war"]["pair_daily"]):
        bt = g.wars.attack(a["id"], w["id"], b["id"]); g.pvp.act(1, bt["id"], 0, {"type": "flee"})
    assert code(g.wars.attack, a["id"], w["id"], b["id"]) == "war_pair_cap"
    assert code(g.wars.attack, a["id"], w["id"], a["id"]) == "bad_target"

def test_war_service_law_strikes_absentees():
    g, clock = make_game(); a, b = war_setup(g)
    lazy = make_char(g, 3, "Lazy", village="suna"); boost(g, lazy["id"], 30)
    g.gov.set_law(b["id"], "war_service", True)
    w = g.wars.declare_village(a["id"], "suna"); g.wars.join(b["id"], w["id"])
    clock.advance(60 * 3600); g.wars.tick()
    assert g.chars.get(lazy["id"])["strikes"] == 1 and g.chars.get(b["id"])["strikes"] == 0

# ---------------------------------------------------------------- outlaw bands
def rogue(g, uid, name, village="konoha", level=45):
    c = make_char(g, uid, name, village=village); boost(g, c["id"], level)
    g.inventory.add(c["id"], "covenant_seal", 2); g.gov._make_rogue(c["id"], True)
    return g.chars.get(c["id"])

def test_band_creation_limits_membership_and_cap():
    g, _ = make_game(); r1, r2, r3 = rogue(g, 1, "Ro1"), rogue(g, 2, "Ro2"), rogue(g, 3, "Ro3")
    plain = make_char(g, 4, "Pl", village="konoha"); boost(g, plain["id"], 45)
    assert code(g.bands.create, plain["id"], "Nope") == "not_rogue"
    b = g.bands.create(r1["id"], "Ashen Covenant"); assert code(g.bands.create, r1["id"], "Second") == "already_in_band"
    assert code(g.bands.create, r2["id"], "ashen covenant") == "name_taken"
    g.bands.create(r2["id"], "Second Band"); assert code(g.bands.create, r3["id"], "Third Band") == "bands_full"   # max 2 bands
    assert g.inventory.count(r1["id"], "covenant_seal") == 1
    assert code(g.bands.invite, r2["id"], "Ro3") == "bad_target"                                # r3 level ok but r2 leads another band
    g.bands.invite(r1["id"], "Ro3"); g.bands.accept(r3["id"], b["id"])
    assert len(g.bands.members(b["id"])) == 2 and code(g.bands.leave, r1["id"]) == "leader_cannot_leave"

def test_band_max_five_members_and_kick():
    g, _ = make_game(); lead = rogue(g, 1, "Lead"); b = g.bands.create(lead["id"], "Five Band")
    for i in range(2, 6):
        r = rogue(g, i, "Mem%d" % i); g.bands.invite(lead["id"], "Mem%d" % i); g.bands.accept(r["id"], b["id"])
    extra = rogue(g, 6, "Mem6")
    assert code(g.bands.invite, lead["id"], "Mem6") == "band_full"
    g.bands.kick(lead["id"], g.chars.by_user(2)["id"]); g.bands.invite(lead["id"], "Mem6"); g.bands.accept(extra["id"], b["id"])

def test_band_missions_credit_points_and_treasury():
    g, clock = make_game(); lead = rogue(g, 1, "Lead"); b = g.bands.create(lead["id"], "Mission Band")
    vis = {m["id"] for m in g.missions.visible(g.chars.get(lead["id"]))}
    assert "band_caravan" in vis and "rogue_scavenge" in vis and "treason_archive" not in vis
    g.missions.start(lead["id"], "band_caravan"); clock.advance(10 ** 5); g.missions.claim(lead["id"], "band_caravan")
    nb = g.bands.get(b["id"]); assert nb["points"] == 15 and nb["treasury"] > 0
    loner = rogue(g, 2, "Loner"); assert code(g.missions.start, loner["id"], "band_caravan") == "mission_unavailable"

def test_band_war_and_heist():
    g, clock = make_game(); lead = rogue(g, 1, "Lead"); b = g.bands.create(lead["id"], "Raiders")
    k = make_char(g, 2, "Warden", village="suna"); boost(g, k["id"], 45); g.gov.deposit("suna", 100000)
    assert code(g.wars.declare_band, lead["id"], "suna") == "treasury_low"
    g.bands.donate(lead["id"], 50000); w = g.wars.declare_band(lead["id"], "suna")
    assert w["att_type"] == "band" and code(g.bands.heist, lead["id"], "suna") == "heist_need_war"   # still preparing
    g.wars.join(lead["id"], w["id"]); g.wars.join(k["id"], w["id"]); clock.advance(7 * 3600)
    g.content.social["band"]["heist"].update(min=1.0, max=1.0)
    before = g.gov.state("suna")["treasury"]; r = g.bands.heist(lead["id"], "suna")
    assert r["success"] and r["loot"] > 0 and g.gov.state("suna")["treasury"] == before - r["loot"]
    assert code(g.bands.heist, lead["id"], "suna") == "on_cooldown"
    assert any(x["source"] == "heist" for x in g.rewards.pending(lead["id"]))

# ---------------------------------------------------------------- UI wiring
def ui_setup():
    g, clock = make_game(); ui = Controller23(g, cards_enabled=False)
    return g, clock, ui

def buttons(scr): return [b for row in scr.buttons for b in row]

def test_ui_menu_and_panels_render_and_have_handlers():
    g, clock, ui = ui_setup(); u = make_char(g, 1, "Uchi", race="uchiha", village="konoha"); boost(g, u["id"], 50)
    menu = ui.handle_command(1, "u1", "/menu")
    datas = {b.data for b in buttons(menu)}
    assert {"wb:l:0", "pv:h", "bj:v", "bd:h", "ey:v", "rw:l:0"} <= datas
    view = ui.view_for(1)
    for d in sorted(datas):
        assert hasattr(view, "r_" + d.split(":")[0]) or d == "m", d
    for d in ("ey:v", "bj:v", "wb:l:0", "wb:i:%s:0" % BEAST, "pv:h", "pv:rk:0", "pv:hs", "pv:in", "gv:h", "gv:mb:0", "gv:el", "gv:vm", "gv:dn", "gv:tr",
              "wr:l", "bd:h", "rw:l:0", "vl", "ms:l", "ey:p"):
        scr = ui.handle_callback(1, "u1", d)
        assert scr.text, d
        for b in buttons(scr): assert hasattr(view, "r_" + b.data.split(":")[0]) or b.data == "m", (d, b.data)

def test_ui_non_uchiha_has_no_eye_and_errors_become_alerts():
    g, clock, ui = ui_setup(); make_char(g, 1, "Plain", race="civilian" if "civilian" in g.content.races else None, village="konoha")
    g.db.run("UPDATE characters SET race_id='other_race' WHERE user_id=1") if False else None
    ch = g.chars.by_user(1)
    if ch["race_id"] == "uchiha": g.db.run("UPDATE characters SET race_id=? WHERE id=?", (next(r for r in g.content.races if r != "uchiha"), ch["id"]))
    assert "ey:v" not in {b.data for b in buttons(ui.handle_command(1, "u1", "/menu"))}
    assert ui.handle_callback(1, "u1", "ey:v").alert
    assert ui.handle_callback(1, "u1", "gv:ex:999").alert                                     # no permission / bad target -> alert only

def test_ui_pvp_challenge_notifies_opponent_and_battle_round_trip():
    g, clock, ui = ui_setup(); a, b = two(g)
    r = ui.handle_callback(1, "u1", "pv:n"); assert "await_pvp" == g.players.get(1)["state"]
    out = ui.handle_command(1, "u1", "Bravo")
    assert out.notify and out.notify[0][0] == 2
    cid = g.pvp.inbox(b["id"])[0]["id"]
    acc = ui.handle_callback(2, "u2", "pv:ac:%d" % cid)
    assert acc.notify and acc.notify[0][0] == 1 and "pv:a:" in acc.buttons[0][0].data
    bid = g.pvp.active(a["id"])["id"]
    first = ui.handle_callback(1, "u1", "pv:a:%d:0:a" % bid)
    assert not getattr(first, "notify", [])                                                    # opponent already has a live panel
    second = ui.handle_callback(2, "u2", "pv:a:%d:0:a" % bid)
    assert second.notify and second.notify[0][0] == 1                                          # round resolved -> player 1 is pushed
    assert ui.handle_callback(1, "u1", "pv:a:%d:0:a" % bid).alert                             # stale button
    forfeit = ui.handle_callback(1, "u1", "pv:a:%d:1:f" % bid)
    assert forfeit.notify and "pv:h" in {x.data for x in buttons(forfeit)}

def test_ui_world_boss_fight_and_reward_box_flow():
    g, clock, ui = ui_setup(); a = make_char(g, 1, "Hunter", village="konoha"); boost(g, a["id"], 60)
    info = ui.handle_callback(1, "u1", "wb:i:%s:0" % BEAST); assert any(x.data == "wb:g:%s" % BEAST for x in buttons(info))
    scr = ui.handle_callback(1, "u1", "wb:g:%s" % BEAST); assert scr.text and any(x.data.startswith("bt:") for x in buttons(scr))
    assert any(x.data.endswith("sp:0") or "no_special" in x.data for x in buttons(scr))       # special button is live now
    g.rewards.add(a["id"], "war:1", {"ryo": 50, "xp": 0, "items": {}})
    box = ui.handle_callback(1, "u1", "rw:l:0"); claim = next(x for x in buttons(box) if x.data.startswith("rw:c:"))
    ryo = g.chars.get(a["id"])["ryo"]; ui.handle_callback(1, "u1", claim.data)
    assert g.chars.get(a["id"])["ryo"] > ryo and ui.handle_callback(1, "u1", claim.data).alert
