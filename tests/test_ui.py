import unittest
from helpers import make_game, make_char, Clock
from kageverse.ui.controller import Controller

class TestUI(unittest.TestCase):
    def setUp(self):
        self.g, self.clk = make_game(3); self.ui = Controller(self.g, admin_ids={99})
    def play(self, uid=1):
        self.ui.handle_command(uid, "u", "/start"); self.ui.handle_command(uid, "u", "Hero%d" % uid)
        self.ui.handle_callback(uid, "u", "cr:race"); self.ui.handle_callback(uid, "u", "cr:village")
        return self.g.chars.by_user(uid)
    def test_creation_via_buttons_only_after_name(self):
        s = self.ui.handle_command(1, "u", "/start"); self.assertIn("KageVerse", s.text)
        self.assertTrue(all(len(b.data) <= 64 for r in s.buttons for b in r))
        ch = self.play(2); self.assertEqual(ch["active"], 1)
    def test_no_reply_keyboard_and_all_callback_data_valid(self):
        self.play(); self.g.economy.earn(self.g.chars.by_user(1)["id"], 5000, "t")
        seen, todo = set(), ["m"]
        skip = ("bt:", "na:")
        while todo and len(seen) < 400:
            d = todo.pop()
            if d in seen: continue
            seen.add(d); s = self.ui.handle_callback(1, "u", d)
            self.assertNotIn(s.alert or "", ("این دکمه دیگر معتبر نیست؛ منو را تازه کنید.",), d)
            if s.text is None: continue
            self.assertLessEqual(len(s.text), 1024, d)
            for row in s.buttons:
                for b in row:
                    self.assertLessEqual(len(b.data.encode()), 64, b.data)
                    # skip state-changing executions in the crawl; they are covered by dedicated tests
                    if any(x in b.data for x in (":use:", ":up:", ":sell:", ":b:", ":ln:", "ms:s:", "ms:c:", "bg:", "lg:")) or b.data.startswith(skip): continue
                    todo.append(b.data)
        self.assertGreater(len(seen), 25)
    def test_battle_through_buttons_and_disabled_reasons(self):
        self.play(); s = self.ui.handle_callback(1, "u", "bi:rogue_genin:mob:0"); self.assertIsNotNone(s.image)
        s = self.ui.handle_callback(1, "u", "bg:rogue_genin"); self.assertIn("🥷", s.text)
        flat = [b for r in s.buttons for b in r]; self.assertTrue(any(b.data.endswith(":a") for b in flat))
        self.assertTrue(any(b.data.startswith("na:phase2") for b in flat))                 # disabled w/ reason
        stale = [b.data for b in flat if b.data.endswith(":a")][0]
        s2 = self.ui.handle_callback(1, "u", stale); self.assertIsNotNone(s2.text)
        s3 = self.ui.handle_callback(1, "u", stale)                                          # repeated click: stale, no extra round
        b = self.g.combat.active(self.g.chars.by_user(1)["id"])
        if b: self.assertEqual(b["turn"], 1)
        r = self.ui.handle_callback(1, "u", "na:phase2:0"); self.assertIsNone(r.text); self.assertTrue(r.alert)
    def test_double_sell_click_is_idempotent(self):
        self.play(); cid = self.g.chars.by_user(1)["id"]; self.g.inventory.add(cid, "iron_ore", 4)
        row = self.g.db.one("SELECT id FROM inventory WHERE item_id='iron_ore'")
        s = self.ui.handle_callback(1, "u", f"iv:sx:{row['id']}:0:2"); yes = s.buttons[0][0].data
        self.ui.handle_callback(1, "u", yes); ryo = self.g.chars.get(cid)["ryo"]
        r = self.ui.handle_callback(1, "u", yes)                                             # second click
        self.assertEqual(self.g.chars.get(cid)["ryo"], ryo); self.assertEqual(self.g.inventory.count(cid, "iron_ore"), 2)
    def test_language_switch_and_admin_guard(self):
        self.play(); s = self.ui.handle_callback(1, "u", "lg:en"); self.assertIn("Choose a section", s.text)
        self.assertIn("No permission", self.ui.handle_command(1, "u", "/admin_ryo Hero1 5").text)
        self.assertEqual(self.ui.handle_command(99, "a", "/admin_ryo Hero1 5").text, "OK")
    def test_cards_render_png(self):
        self.play(); s = self.ui.handle_callback(1, "u", "pf"); self.assertTrue(s.image.startswith(b"\x89PNG"))

if __name__ == "__main__": unittest.main()
