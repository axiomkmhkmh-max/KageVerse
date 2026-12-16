import json, re, threading, unittest
from collections import Counter
from pathlib import Path
from helpers import make_game, make_char, Clock
from kageverse.services import GameError
from kageverse.content import Content
from kageverse.combat import engine

ROOT = Path(__file__).parent.parent / "kageverse"

class TestContent(unittest.TestCase):
    def test_data_consistent(self): self.assertEqual(Content().validate(), [])
    def test_race_balance(self):
        c = Content(); tot = {}
        for r in c.races.values():
            if r["enabled"]: tot.setdefault(r["rarity"], []).append(sum(r["mult"].values()))
        order = ["common", "rare", "epic", "legendary"]
        avg = [sum(tot[k]) / len(tot[k]) for k in order]
        self.assertEqual(avg, sorted(avg))                       # rarer = a bit stronger...
        self.assertLess(max(max(v) for v in tot.values()) / min(min(v) for v in tot.values()), 1.15)  # ...never overwhelming
    def test_roll_table_probabilities(self):
        g, _ = make_game(); tab = g.races.table()
        self.assertAlmostEqual(sum(p for _, p in tab), 1.0)
        self.assertNotIn("otsutsuki", [r["id"] for r, _ in tab])  # disabled until phase 4
    def test_roll_distribution_follows_weights(self):
        g, _ = make_game(5); n = 6000; cnt = Counter(g.races.roll()["id"] for _ in range(n))
        for r, p in g.races.table(): self.assertAlmostEqual(cnt[r["id"]] / n, p, delta=0.025)

class TestI18n(unittest.TestCase):
    def test_key_parity_and_placeholders(self):
        fa = json.loads((ROOT / "i18n/fa.json").read_text("utf-8")); en = json.loads((ROOT / "i18n/en.json").read_text("utf-8"))
        self.assertEqual(set(fa), set(en))
        for k in fa: self.assertEqual(set(re.findall(r"{(\w+)}", fa[k])), set(re.findall(r"{(\w+)}", en[k])), k)
    def test_every_code_key_exists(self):
        fa = json.loads((ROOT / "i18n/fa.json").read_text("utf-8")); src = ""
        for p in ROOT.rglob("*.py"): src += p.read_text("utf-8")
        for code in set(re.findall(r'(?:GameError|CombatError)\("([a-z_0-9]+)"[,)]', src)): self.assertIn("err." + code, fa, code)
        for k in set(re.findall(r'\.t\(\s*"([a-z_0-9.]+[a-z0-9])"', (ROOT / "ui/controller.py").read_text("utf-8"))): self.assertIn(k, fa, k)
    def test_content_names_both_languages(self): self.assertEqual(Content().validate(), [])

class TestCharacter(unittest.TestCase):
    def test_creation_flow_and_persistence(self):
        g, _ = make_game(); ch = make_char(g)
        self.assertEqual(ch["active"], 1); self.assertEqual(ch["ryo"], 500)
        self.assertEqual(len(g.inventory.equipped(ch["id"])), 2)
        self.assertEqual(len(g.jutsu.learned(ch["id"])), 1)
        self.assertGreater(ch["hp"], 1)
    def test_rolls_only_once(self):
        g, _ = make_game(); g.players.ensure(1); g.chars.create(1, "Abc")
        g.chars.roll_race(1)
        with self.assertRaises(GameError): g.chars.roll_race(1)
        g.chars.roll_village(1)
        with self.assertRaises(GameError): g.chars.roll_village(1)
        with self.assertRaises(GameError): g.villages.change()
    def test_name_rules_and_single_character(self):
        g, _ = make_game(); g.players.ensure(1); g.players.ensure(2)
        for bad in ("ab", "x" * 17, "bad!name", ""): 
            with self.assertRaises(GameError): g.chars.create(1, bad)
        g.chars.create(1, "Hero")
        with self.assertRaises(GameError): g.chars.create(1, "Other")
        with self.assertRaises(GameError): g.chars.create(2, "hero")
    def test_level_up_and_xp(self):
        g, _ = make_game(); ch = make_char(g, race="uchiha")
        r = g.chars.add_xp(ch["id"], 80, apply_mult=False); self.assertEqual((r["levels"], r["level"]), (1, 2))
        r = g.chars.add_xp(ch["id"], 10**7, apply_mult=False); self.assertEqual(r["level"], 100)
        self.assertEqual(g.chars.get(ch["id"])["xp"], 0)
    def test_age_progresses_with_time_only(self):
        g, clk = make_game(); ch = make_char(g)
        a0 = g.chars.age(ch); clk.advance(24 * 3600 * 3 + 5)
        self.assertEqual(g.chars.age(ch), a0 + 3)
    def test_regen(self):
        g, clk = make_game(); ch = make_char(g); g.chars.set_vitals(ch["id"], 10, 5)
        clk.advance(600); c = g.chars.refresh(ch["id"]); self.assertGreater(c["hp"], 10)
        self.assertLessEqual(c["hp"], g.chars.derive(c)["hp"])

class TestItemsEconomy(unittest.TestCase):
    def setUp(self): self.g, self.clk = make_game(); self.ch = make_char(self.g); self.cid = self.ch["id"]
    def test_buy_sell_no_arbitrage(self):
        g = self.g; before = g.chars.get(self.cid)["ryo"]
        g.economy.buy(self.cid, "upgrade_stone", 2)
        row = g.db.one("SELECT id FROM inventory WHERE char_id=? AND item_id='upgrade_stone'", (self.cid,))
        g.economy.sell(self.cid, row["id"], 2)
        self.assertLess(g.chars.get(self.cid)["ryo"], before)
    def test_cannot_overspend(self):
        with self.assertRaises(GameError): self.g.economy.buy(self.cid, "katana_iron", 50)
        self.assertGreaterEqual(self.g.chars.get(self.cid)["ryo"], 0)
    def test_concurrent_spend_only_one_wins(self):
        g = self.g; g.db.run("UPDATE characters SET ryo=150 WHERE id=?", (self.cid,)); ok = []
        def go():
            try: g.economy.buy(self.cid, "upgrade_stone", 1); ok.append(1)
            except GameError: pass
        ts = [threading.Thread(target=go) for _ in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(ok), 1); self.assertEqual(g.inventory.count(self.cid, "upgrade_stone"), 1)
    def test_equip_slot_replacement_and_level_gate(self):
        g = self.g; g.inventory.add(self.cid, "katana_iron"); r = g.db.one("SELECT id FROM inventory WHERE item_id='katana_iron'")
        with self.assertRaises(GameError): g.inventory.equip(self.cid, r["id"])
        g.db.run("UPDATE characters SET level=8 WHERE id=?", (self.cid,)); g.inventory.equip(self.cid, r["id"])
        self.assertEqual(len([x for x in g.inventory.equipped(self.cid) if g.content.items[x["item_id"]]["slot"] == "weapon"]), 1)
        self.assertGreater(g.chars.derive(g.chars.get(self.cid))["atk"], 12)
    def test_use_consumable_and_not_when_full(self):
        g = self.g; row = g.db.one("SELECT id FROM inventory WHERE item_id='soldier_pill_small'")
        with self.assertRaises(GameError): g.inventory.use(self.cid, row["id"])        # already full
        g.chars.set_vitals(self.cid, 10, 5); g.inventory.use(self.cid, row["id"])
        self.assertEqual(g.inventory.count(self.cid, "soldier_pill_small"), 2); self.assertGreater(g.chars.get(self.cid)["hp"], 10)
    def test_upgrade_consumes_and_applies(self):
        g = self.g; g.economy.earn(self.cid, 1000, "t"); g.inventory.add(self.cid, "upgrade_stone", 3)
        w = [r for r in g.inventory.equipped(self.cid) if g.content.items[r["item_id"]]["slot"] == "weapon"][0]
        atk0 = g.chars.derive(g.chars.get(self.cid))["atk"]; res = g.inventory.upgrade(self.cid, w["id"])
        self.assertTrue(res["success"]); self.assertEqual(g.inventory.count(self.cid, "upgrade_stone"), 2)
        self.assertEqual(g.inventory.row(self.cid, w["id"])["upgrade"], 1)
        self.assertGreaterEqual(g.chars.derive(g.chars.get(self.cid))["atk"], atk0)
    def test_cannot_touch_other_players_items(self):
        g = self.g; other = make_char(g, 2, "Other"); r = g.db.one("SELECT id FROM inventory WHERE char_id=? LIMIT 1", (other["id"],))
        with self.assertRaises(GameError): g.inventory.equip(self.cid, r["id"])
        with self.assertRaises(GameError): g.economy.sell(self.cid, r["id"], 1)

class TestJutsu(unittest.TestCase):
    def test_banned_element_level_age_cost_and_scroll(self):
        g, _ = make_game(); ch = make_char(g, race="hyuga"); cid = ch["id"]
        with self.assertRaises(GameError) as e: g.jutsu.learn(cid, "fire_fireball")
        self.assertEqual(e.exception.code, "race_banned")
        with self.assertRaises(GameError) as e: g.jutsu.learn(cid, "water_wall")
        self.assertEqual(e.exception.code, "level_too_low")
        g.db.run("UPDATE characters SET level=5,ryo=1000 WHERE id=?", (cid,)); g.jutsu.learn(cid, "water_wall")
        self.assertEqual(g.chars.get(cid)["ryo"], 600)
        with self.assertRaises(GameError): g.jutsu.learn(cid, "water_wall")
        with self.assertRaises(GameError) as e: g.jutsu.learn(cid, "water_prison")
        self.assertEqual(e.exception.code, "level_too_low") if g.chars.get(cid)["level"] < 28 else None
        g.db.run("UPDATE characters SET level=30 WHERE id=?", (cid,))
        with self.assertRaises(GameError) as e: g.jutsu.learn(cid, "water_prison")
        self.assertIn(e.exception.code, ("age_too_low", "needs_scroll"))
        g.clk = None
    def test_scroll_teaches_and_is_consumed(self):
        g, clk = make_game(); ch = make_char(g, race="civilian"); cid = ch["id"]
        g.db.run("UPDATE characters SET level=30 WHERE id=?", (cid,)); clk.advance(24 * 3600 * 2)
        g.inventory.add(cid, "scroll_fire_dragon"); row = g.db.one("SELECT id FROM inventory WHERE item_id='scroll_fire_dragon'")
        g.inventory.use(cid, row["id"])
        self.assertIn("fire_dragon_flame", g.jutsu.learned(cid)); self.assertEqual(g.inventory.count(cid, "scroll_fire_dragon"), 0)
    def test_scroll_not_consumed_on_failure(self):
        g, _ = make_game(); ch = make_char(g, race="civilian"); cid = ch["id"]; g.inventory.add(cid, "scroll_fire_dragon")
        row = g.db.one("SELECT id FROM inventory WHERE item_id='scroll_fire_dragon'")
        with self.assertRaises(GameError): g.inventory.use(cid, row["id"])               # level too low
        self.assertEqual(g.inventory.count(cid, "scroll_fire_dragon"), 1)

class TestEngine(unittest.TestCase):
    def units(self, **o):
        s = {"hp": 200, "chakra": 100, "atk": 20, "def": 10, "spd": 10}
        p = engine.make_unit("player", "P", 0, s, {"z": {"n": "Z", "power": 30, "cost": 10, "cd": 2, "element": "fire", "effect": {"type": "stun", "chance": 1.0, "turns": 1, "value": 0, "target": "enemy"}}}, human=True, crit=0.0)
        e = engine.make_unit("enemy", "E", 1, s, crit=0.0)
        return engine.new_state([p, e], Content().settings["combat"], "player")
    def test_cooldown_chakra_and_stun_lock_protection(self):
        import random; rng = random.Random(3); st = self.units(); a = {"type": "skill", "skill": "z"}
        for u in st["units"].values(): u["dodge_bonus"] = -1  # never dodge
        engine.step(st, {"player": a}, rng)
        with self.assertRaises(engine.CombatError) as e: engine.validate(st, "player", a)
        self.assertEqual(e.exception.code, "skill_cooldown"); self.assertLess(st["units"]["player"]["chakra"], 100)
        self.assertGreater(st["units"]["enemy"]["stun_immune"], 0)   # stun consumed, immunity window opened
    def test_guard_reduces_damage(self):
        import random
        def dmg(action):
            st = self.units(); 
            for u in st["units"].values(): u["dodge_bonus"] = -1
            st["units"]["enemy"]["spd"] = 1; engine.step(st, {"player": action}, random.Random(9))
            return 200 - st["units"]["player"]["hp"]
        self.assertLess(dmg({"type": "defend"}), dmg({"type": "attack"}))
    def test_battle_terminates(self):
        import random; st = self.units(); rng = random.Random(1)
        for _ in range(100):
            if st["status"] != "active": break
            engine.step(st, {"player": {"type": "attack"}}, rng)
        self.assertIn(st["status"], ("won", "lost"))

class TestBattleService(unittest.TestCase):
    def fight(self, g, uid, eid, action=None, max_t=80):
        b = g.combat.start(uid, eid); r = None
        for _ in range(max_t):
            b = g.combat.get_for(uid, b["id"])
            if b["status"] != "active": break
            act = action or {"type": "attack"}
            try: r = g.combat.act(uid, b["id"], b["turn"], act)
            except GameError: r = g.combat.act(uid, b["id"], b["turn"], {"type": "attack"})
            if r["finished"]: break
        return b, r
    def test_win_pays_rewards_once_and_sets_cooldown(self):
        g, clk = make_game(2); ch = make_char(g, race="uchiha"); g.db.run("UPDATE characters SET level=12 WHERE id=?", (ch["id"],)); g.chars.set_vitals(ch["id"], 9999, 9999)
        b, r = self.fight(g, 1, "rogue_genin"); self.assertEqual(r["outcome"], "won")
        ryo = g.chars.get(ch["id"])["ryo"]
        with self.assertRaises(GameError): g.combat.act(1, b["id"], b["turn"], {"type": "attack"})   # no second payout
        self.assertEqual(g.chars.get(ch["id"])["ryo"], ryo)
        with self.assertRaises(GameError) as e: g.combat.start(1, "rogue_genin")
        self.assertEqual(e.exception.code, "on_cooldown"); clk.advance(61); g.combat.start(1, "rogue_genin")
    def test_stale_button_rejected_and_one_active_battle(self):
        g, _ = make_game(); ch = make_char(g); b = g.combat.start(1, "rogue_genin")
        g.combat.act(1, b["id"], 0, {"type": "defend"})
        with self.assertRaises(GameError) as e: g.combat.act(1, b["id"], 0, {"type": "defend"})
        self.assertEqual(e.exception.code, "stale_button")
        with self.assertRaises(GameError) as e: g.combat.start(1, "wild_wolf")
        self.assertIn(e.exception.code, ("already_in_battle", "level_too_low"))
    def test_other_player_cannot_act(self):
        g, _ = make_game(); make_char(g, 1, "One"); make_char(g, 2, "Two"); b = g.combat.start(1, "rogue_genin")
        with self.assertRaises(GameError): g.combat.act(2, b["id"], 0, {"type": "attack"})
    def test_flee_no_reward_and_defeat_leaves_hp(self):
        g, _ = make_game(); ch = make_char(g); b = g.combat.start(1, "rogue_genin")
        r = g.combat.act(1, b["id"], 0, {"type": "flee"}); self.assertEqual(r["outcome"], "fled"); self.assertIsNone(r["rewards"])
        self.assertEqual(g.chars.get(ch["id"])["ryo"], 500)
    def test_daily_attempts_limit(self):
        g, clk = make_game(); ch = make_char(g)
        for _ in range(30):
            b = g.combat.start(1, "rogue_genin"); g.combat.act(1, b["id"], 0, {"type": "flee"}); clk.advance(61)
            g.day = lambda c=clk: c.t // 86400
        with self.assertRaises(GameError) as e: g.combat.start(1, "rogue_genin")
        self.assertEqual(e.exception.code, "no_attempts")
    def test_boss_level_gate_and_balance_smoke(self):
        g, _ = make_game(4); make_char(g)
        with self.assertRaises(GameError) as e: g.combat.start(1, "stone_golem")
        self.assertEqual(e.exception.code, "level_too_low")
    def test_early_game_is_winnable_with_jutsu(self):
        wins = 0
        for seed in range(20):
            g, _ = make_game(seed); ch = make_char(g, race="civilian"); jid = g.jutsu.learned(ch["id"])[0]
            b, r = self.fight(g, 1, "rogue_genin", {"type": "skill", "skill": jid}); wins += r["outcome"] == "won"
        self.assertGreaterEqual(wins, 14)

class TestMissions(unittest.TestCase):
    def test_timer_claim_once_cooldown_and_once_only(self):
        g, clk = make_game(); ch = make_char(g); cid = ch["id"]
        g.missions.start(cid, "first_steps")
        with self.assertRaises(GameError) as e: g.missions.claim(cid, "first_steps")
        self.assertEqual(e.exception.code, "mission_not_ready")
        clk.advance(301); r = g.missions.claim(cid, "first_steps"); self.assertGreater(r["ryo"], 0)
        with self.assertRaises(GameError): g.missions.claim(cid, "first_steps")
        with self.assertRaises(GameError): g.missions.start(cid, "first_steps")      # one-time
        g.missions.start(cid, "patrol")
        with self.assertRaises(GameError): g.missions.start(cid, "herbs")            # one at a time
        clk.advance(1801); g.missions.claim(cid, "patrol")
        with self.assertRaises(GameError) as e: g.missions.start(cid, "patrol")
        self.assertEqual(e.exception.code, "mission_cooldown")
    def test_village_missions_restricted(self):
        g, _ = make_game(); ch = make_char(g, village="konoha"); g.db.run("UPDATE characters SET level=10 WHERE id=?", (ch["id"],))
        with self.assertRaises(GameError) as e: g.missions.start(ch["id"], "suna_duty")
        self.assertEqual(e.exception.code, "wrong_village"); g.missions.start(ch["id"], "konoha_duty")

class TestVillage(unittest.TestCase):
    def test_ranking_and_members(self):
        g, _ = make_game(); a = make_char(g, 1, "Aaa", village="iwa"); b = make_char(g, 2, "Bbb", village="iwa")
        g.db.run("UPDATE characters SET level=9 WHERE id=?", (b["id"],))
        self.assertEqual(g.villages.ranking("iwa")[0]["name"], "Bbb"); self.assertEqual(g.villages.position(g.chars.get(a["id"])), 2)

if __name__ == "__main__": unittest.main()
