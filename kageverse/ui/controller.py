"""Framework-independent UI layer: turns commands/callbacks into Screens (caption + inline buttons + optional card).
The Telegram adapter only renders Screens, so every button below is testable without Telegram."""
import json, math
from dataclasses import dataclass, field
from typing import Optional, List
from ..services import GameError
from ..content import loc
from ..i18n import t as _t
from . import cards as C
from .design import ICON, bar, fmt, fmt_time

@dataclass
class Button:
    text: str
    data: str

@dataclass
class Screen:
    text: Optional[str]                 # None = only show alert, keep current panel
    buttons: List[List[Button]] = field(default_factory=list)
    image: Optional[bytes] = None
    alert: Optional[str] = None

class Controller:
    def __init__(self, game, admin_ids=(), cards_enabled=True):
        self.g = game; self.admin_ids = set(admin_ids); self.cards = cards_enabled

    def handle_command(self, user_id, username, text):
        try:
            u = self.g.players.ensure(user_id, username)
        except GameError:
            return Screen(_t("fa", "err.banned"))
        return _View(self, u).command((text or "").strip())

    def handle_callback(self, user_id, username, data):
        try:
            u = self.g.players.ensure(user_id, username)
        except GameError:
            return Screen(None, alert=_t("fa", "err.banned"))
        return _View(self, u).callback(data)

PAGE = 6

class _View:
    def __init__(s, ctl, user):
        s.ctl = ctl; s.g = ctl.g; s.u = user; s.lang = user["lang"]; s.c = ctl.g.content

    # ---- helpers ------------------------------------------------------
    def t(s, key, **kw): return _t(s.lang, key, **kw)
    def n(s, o): return loc(o, s.lang)
    def img(s, fn, *a):
        return fn(*a) if s.ctl.cards else None
    def err(s, e):
        p = dict(e.params)
        if "secs" in p: p["secs"] = fmt_time(p["secs"])
        if "item" in p and p["item"] in s.c.items: p["item"] = s.n(s.c.items[p["item"]]["n"])
        return s.t("err." + e.code, **p)
    def B(s, text, data): return Button(text, data)
    def nav(s, back, refresh=None):
        row = [Button(ICON["back"] + " " + s.t("ui.back"), back)]
        if refresh: row.append(Button(ICON["refresh"] + " " + s.t("ui.refresh"), refresh))
        return row
    def dis(s, text, code, n=0): return Button(ICON["lock"] + " " + text, f"na:{code}:{n}")
    def page(s, items, p):
        pages = max(1, math.ceil(len(items) / PAGE)); p = max(0, min(p, pages - 1))
        return items[p * PAGE:(p + 1) * PAGE], p, pages
    def pager(s, base, p, pages):
        if pages <= 1: return []
        row = []
        if p > 0: row.append(Button("◀", f"{base}:{p-1}"))
        row.append(Button(f"{p+1}/{pages}", f"{base}:{p}"))
        if p < pages - 1: row.append(Button("▶", f"{base}:{p+1}"))
        return [row]
    def ico(s, k): return ICON.get(k, "•")
    def eff_text(s, e):
        if not e: return "-"
        return s.t("eff." + e["type"], chance=int(e.get("chance", 1) * 100), turns=e.get("turns", 1),
                   value=int(e.get("value", 0) * 100)) + (" (" + s.t("eff.self") + ")" if e.get("target") == "self" else "")
    def confirm(s, text, yes, no):
        return Screen(text, [[Button(ICON["ok"] + " " + s.t("ui.confirm"), yes), Button(ICON["back"] + " " + s.t("ui.cancel"), no)]])

    # ---- entry --------------------------------------------------------
    def command(s, text):
        cmd = text.split()[0].lower() if text else ""
        if cmd.startswith("/admin"): return s.admin(text)
        ch = s.g.chars.by_user(s.u["user_id"])
        if cmd in ("/start", "/menu") or not text.startswith("/") and not (s.u["state"] == "await_name" and not ch):
            if ch and ch["active"]: return s.menu()
            return s.creation_entry(ch)
        if s.u["state"] == "await_name" and not ch:
            return s.set_name(text)
        return s.menu() if ch and ch["active"] else s.creation_entry(ch)

    def callback(s, data):
        p = data.split(":")
        try:
            r = getattr(s, "r_" + p[0], None)
            if not r: return Screen(None, alert=s.t("ui.unknown"))
            if p[0] not in ("lg", "na", "cr") and not s.g.chars.by_user(s.u["user_id"]) :
                return s.creation_entry(None)
            return r(*p[1:])
        except GameError as e:
            return Screen(None, alert=s.err(e))

    # ---- creation -----------------------------------------------------
    def creation_entry(s, ch):
        if ch is None:
            s.g.players.set_state(s.u["user_id"], "await_name")
            return Screen(s.t("cr.welcome"), [[Button("فارسی", "lg:fa"), Button("English", "lg:en")]])
        return s.cr_status(ch)

    def set_name(s, text):
        try:
            ch = s.g.chars.create(s.u["user_id"], text)
        except GameError as e:
            return Screen(s.err(e))
        s.g.players.set_state(s.u["user_id"], None)
        return s.cr_status(ch)

    def cr_status(s, ch, note=""):
        rows = []
        if not ch["race_rolled"]: rows.append([Button("🎲 " + s.t("cr.roll_race"), "cr:race")])
        if not ch["village_rolled"]: rows.append([Button("🎲 " + s.t("cr.roll_village"), "cr:village")])
        if ch["active"]: rows = [[Button("▶ " + s.t("cr.enter"), "m")]]
        race = s.n(s.c.races[ch["race_id"]]["n"]) if ch["race_id"] else "—"
        vil = s.n(s.c.villages[ch["village_id"]]["n"]) if ch["village_id"] else "—"
        return Screen(note + s.t("cr.status", name=ch["name"], race=race, village=vil), rows)

    def r_cr(s, what):
        uid = s.u["user_id"]
        if what == "race":
            r = s.g.chars.roll_race(uid)
            prob = dict((x["id"], p) for x, p in s.g.races.table())[r["id"]]
            note = s.t("cr.race_result", race=s.n(r["n"]), rarity=s.t("rarity." + r["rarity"]),
                       desc=s.n(r["d"]), prob="%.1f" % (prob * 100)) + "\n\n"
        else:
            v = s.g.chars.roll_village(uid) if what == "village" else None
            note = s.t("cr.village_result", village=s.n(v["n"]), perk=s.n(v["perk_text"]), kage=s.n(v["kage"])) + "\n\n"
        return s.cr_status(s.g.chars.by_user(uid), note)

    def r_lg(s, lang):
        s.g.players.set_lang(s.u["user_id"], lang); s.u["lang"] = s.lang = lang
        ch = s.g.chars.by_user(s.u["user_id"])
        if ch and ch["active"]: return s.menu()
        return s.creation_entry(ch)

    def r_na(s, code, n="0"):
        n = int(n)
        return Screen(None, alert=s.t("err." + code, level=n, secs=fmt_time(n), need=n, turns=n))

    # ---- main menu / profile -----------------------------------------
    def menu(s):
        v = s.view()
        txt = s.t("menu.title", name=v["name"], rank=s.n(v["rank"]["n"]), level=v["level"],
                  hp=bar(v["hp"], v["max_hp"]), hpn=f"{v['hp']}/{v['max_hp']}",
                  ch=bar(v["chakra"], v["max_chakra"]), chn=f"{v['chakra']}/{v['max_chakra']}", ryo=fmt(v["ryo"]))
        b = s.B
        rows = [[b("🥷 " + s.t("m.character"), "pf"), b("🎒 " + s.t("m.inventory"), "iv:l:0")],
                [b("🌀 " + s.t("m.jutsu"), "jt:l:0"), b("⚔️ " + s.t("m.combat"), "bs:mob:0")],
                [b("📜 " + s.t("m.missions"), "ms:l"), b("🏯 " + s.t("m.village"), "vl")],
                [b("👹 " + s.t("m.bosses"), "bs:boss:0"), b("🏪 " + s.t("m.shop"), "sh:l:0")],
                [b("🏆 " + s.t("m.ranking"), "rk:g"), b("🌐 " + s.t("m.language"), "lg:" + ("en" if s.lang == "fa" else "fa"))],
                [b(ICON["refresh"] + " " + s.t("ui.refresh"), "m")]]
        act = s.g.combat.active(v["id"])
        if act: rows.insert(0, [b("⚔️ " + s.t("bt.resume"), f"bt:{act['id']}:{act['turn']}:v")])
        return Screen(txt, rows)

    def r_m(s): return s.menu()

    def view(s):
        ch = s.g.chars.require_active(s.u["user_id"])
        return s.g.chars.view(ch)

    def r_pf(s):
        v = s.view(); st = v["stats"]
        eq = {s.c.items[r["item_id"]]["slot"]: r for r in s.g.inventory.equipped(v["id"])}
        def nm(slot):
            r = eq.get(slot)
            return (s.n(s.c.items[r["item_id"]]["n"]) + (f" +{r['upgrade']}" if r["upgrade"] else "")) if r else "—"
        race = s.c.races[v["race_id"]]; vil = s.c.villages[v["village_id"]]
        txt = s.t("pf.text", name=v["name"], race=s.n(race["n"]), rarity=s.t("rarity." + race["rarity"]),
                  village=s.n(vil["n"]), level=v["level"], xp=f"{v['xp']}/{v['xp_next']}", age=v["age"],
                  rank=s.n(v["rank"]["n"]), hp=f"{v['hp']}/{v['max_hp']}", chakra=f"{v['chakra']}/{v['max_chakra']}",
                  atk=st["atk"], df=st["def"], spd=st["spd"], crit=int(st["crit"] * 100), ryo=fmt(v["ryo"]),
                  weapon=nm("weapon"), armor=nm("armor"), racedesc=s.n(race["d"]), perk=s.n(vil["perk_text"]),
                  jutsu=len(s.g.jutsu.learned(v["id"])))
        return Screen(txt, [s.nav("m", "pf")], s.img(C.profile, v, s.c))

    # ---- enemies (combat + bosses) -----------------------------------
    def r_bs(s, kind, p="0"):
        v = s.view()
        lst = [e for e in s.g.bosses.catalog() if e["kind"] == kind]
        chunk, p, pages = s.page(lst, int(p))
        rows = []
        for e in chunk:
            reason, _ = s.g.bosses.availability(v["id"], e["id"])
            mark = ICON["lock"] if reason == "level_too_low" else ("⏳" if reason else "▶")
            rows.append([Button(f"{mark} {s.n(e['n'])} · Lv {e['level_req']}", f"bi:{e['id']}:{kind}:{p}")])
        rows += s.pager("bs:" + kind, p, pages)
        rows.append(s.nav("m", f"bs:{kind}:{p}"))
        return Screen(s.t("bs.title_" + kind), rows)

    def r_bi(s, eid, kind="mob", p="0"):
        v = s.view(); e = s.g.bosses.d(eid); st = e["stats"]
        reason, prm = s.g.bosses.availability(v["id"], eid)
        drops = ", ".join(f"{s.n(s.c.items[d['item']]['n'])} ({d['chance']*100:g}%)" for d in e["drops"])
        txt = s.t("bi.text", name=s.n(e["n"]), kind=s.t("kind." + e["kind"]), loc=s.n(e["location"]), level=e["level_req"],
                  hp=fmt(st["hp"]), atk=st["atk"], df=st["def"], spd=st["spd"], xp=fmt(e["reward"]["xp"]),
                  ryo="%s–%s" % tuple(fmt(x) for x in e["reward"]["ryo"]), drops=drops,
                  left=s.g.bosses.attempts_left(v["id"], eid), cd=e["cooldown_min"])
        fight = s.dis(s.t("bi.fight"), reason, prm.get("level", prm.get("secs", 0))) if reason else Button("⚔️ " + s.t("bi.fight"), f"bg:{eid}")
        return Screen(txt, [[fight], s.nav(f"bs:{kind}:{p}", f"bi:{eid}:{kind}:{p}")], s.img(C.boss, e))

    def r_bg(s, eid):
        try:
            b = s.g.combat.start(s.u["user_id"], eid)
        except GameError as e:
            if e.code != "already_in_battle": raise
            v = s.view(); b = s.g.combat.active(v["id"])
        return s.battle_screen(b)

    # ---- battle -------------------------------------------------------
    def ename(s, st): return s.n(st["units"]["enemy"]["name"])

    def render_events(s, st, events):
        U = st["units"]
        def nm(uid): return s.n(U[uid]["name"])
        def sk(uid, sid): return s.n(U[uid]["skills"][sid]["n"]) if sid else ""
        out = []
        for e in events:
            k = e["k"]
            if k == "hit":
                key = ("ev.skill_crit" if e["crit"] else "ev.skill") if e["s"] else ("ev.crit" if e["crit"] else "ev.hit")
                out.append(s.t(key, a=nm(e["a"]), t=nm(e["t"]), dmg=e["dmg"], skill=sk(e["a"], e["s"])))
            elif k == "dodge": out.append(s.t("ev.dodge", a=nm(e["a"]), t=nm(e["t"])))
            elif k == "guard": out.append(s.t("ev.guard", a=nm(e["a"])))
            elif k == "evade": out.append(s.t("ev.evade", a=nm(e["a"])))
            elif k == "item": out.append(s.t("ev.item", a=nm(e["a"]), hp=e["hp"], chakra=e["chakra"]))
            elif k == "status": out.append(s.t("ev.status", t=nm(e["t"]), type=s.t("st." + e["type"]), turns=e["turns"]))
            elif k == "burn": out.append(s.t("ev.burn", t=nm(e["t"]), dmg=e["dmg"]))
            elif k == "stunned": out.append(s.t("ev.stunned", a=nm(e["a"])))
            elif k == "enrage": out.append(s.t("ev.enrage", a=nm(e["a"])))
            elif k == "cast": out.append(s.t("ev.cast", a=nm(e["a"]), skill=sk(e["a"], e["s"])))
            elif k == "down": out.append(s.t("ev.down", t=nm(e["t"])))
        return "\n".join(out[-8:])

    def battle_screen(s, b, events=None, alert=None):
        st = s.g.combat.state(b); p = st["units"]["player"]; e = st["units"]["enemy"]; bid, turn = b["id"], b["turn"]
        txt = s.t("bt.text", round=st["round"] + 1, you=p["name"], hp=bar(p["hp"], p["max_hp"]), hpn=f"{p['hp']}/{p['max_hp']}",
                  ch=bar(p["chakra"], p["max_chakra"]), chn=f"{p['chakra']}/{p['max_chakra']}",
                  enemy=s.ename(st), ehp=bar(e["hp"], e["max_hp"]), ehpn=f"{e['hp']}/{e['max_hp']}")
        if events: txt += "\n\n" + s.render_events(st, events)
        usable = [k for k, sk in p["skills"].items() if p["cds"].get(k, 0) <= 0 and p["chakra"] >= sk["cost"]]
        has_items = any(s.c.items[r["item_id"]]["type"] == "consumable" for r in s.g.inventory.list(b["char_id"]))
        pre = f"bt:{bid}:{turn}:"
        rows = [[Button("⚔️ " + s.t("bt.attack"), pre + "a"), Button("🛡 " + s.t("bt.defend"), pre + "d"),
                 Button("💨 " + s.t("bt.dodge"), pre + "v2")],
                [Button("🌀 " + s.t("bt.jutsu"), pre + "j:0") if usable else s.dis(s.t("bt.jutsu"), "no_usable_jutsu"),
                 Button("🎒 " + s.t("bt.item"), pre + "u:0") if has_items else s.dis(s.t("bt.item"), "no_items"),
                 s.dis(s.t("bt.special"), "phase2")],
                [Button("🏃 " + s.t("bt.flee"), pre + "fc"), Button(ICON["refresh"] + " " + s.t("ui.refresh"), pre + "r")]]
        return Screen(txt, rows, s.img(C.battle, st, loc(e["name"], "en"), st["round"] + 1), alert)

    def r_bt(s, bid, turn, what, arg=None, arg2=None):
        uid = s.u["user_id"]; turn = int(turn)
        b = s.g.combat.get_for(uid, int(bid))
        if b["status"] != "active": return s.menu()
        if what in ("v", "r"): return s.battle_screen(b)
        if b["turn"] != turn: return s.battle_screen(b, alert=s.t("err.stale_button"))
        pre = f"bt:{bid}:{turn}:"
        if what == "fc":
            return s.confirm(s.t("bt.flee_confirm"), pre + "f", pre + "v")
        if what == "j":
            st = s.g.combat.state(b); p = st["units"]["player"]
            sk = sorted(p["skills"].items()); chunk, pg, pages = s.page(sk, int(arg or 0)); rows = []
            for jid, k in chunk:
                label = f"{ICON.get(k['element'],'')} {s.n(k['n'])} · {k['cost']}🔵"
                if p["cds"].get(jid, 0) > 0: rows.append([s.dis(label, "skill_cooldown", p["cds"][jid])])
                elif p["chakra"] < k["cost"]: rows.append([s.dis(label, "no_chakra", k["cost"])])
                else: rows.append([Button(label, pre + "s:" + jid)])
            rows += s.pager(pre + "j", pg, pages); rows.append(s.nav(pre + "v"))
            return Screen(s.t("bt.pick_jutsu"), rows)
        if what == "u":
            items = [r for r in s.g.inventory.list(b["char_id"]) if s.c.items[r["item_id"]]["type"] == "consumable"]
            chunk, pg, pages = s.page(items, int(arg or 0))
            rows = [[Button(f"{s.n(s.c.items[r['item_id']]['n'])} ×{r['qty']}", pre + f"i:{r['id']}")] for r in chunk]
            rows += s.pager(pre + "u", pg, pages); rows.append(s.nav(pre + "v"))
            return Screen(s.t("bt.pick_item"), rows)
        action = {"a": {"type": "attack"}, "d": {"type": "defend"}, "v2": {"type": "dodge"}, "f": {"type": "flee"},
                  "s": {"type": "skill", "skill": arg}, "i": {"type": "item", "inv_id": int(arg or 0)}}.get(what)
        if not action: return Screen(None, alert=s.t("ui.unknown"))
        try:
            r = s.g.combat.act(uid, int(bid), turn, action)
        except GameError as e:
            if e.code in ("battle_over", "stale_button"):
                b2 = s.g.combat.get_for(uid, int(bid))
                return s.menu() if b2["status"] != "active" else s.battle_screen(b2, alert=s.err(e))
            return Screen(None, alert=s.err(e))
        if r["finished"]: return s.battle_result(r)
        return s.battle_screen(s.g.combat.get_for(uid, int(bid)), r["events"])

    def battle_result(s, r):
        st = r["state"]; head = s.t("bt.result_" + r["outcome"], enemy=s.ename(st))
        txt = head + "\n\n" + s.render_events(st, r["events"])
        rw = r["rewards"]
        if rw:
            items = ", ".join(f"{s.n(s.c.items[i]['n'])} ×{q}" for i, q in rw["items"].items()) or "—"
            txt += "\n\n" + s.t("bt.rewards", xp=rw["xp"], ryo=fmt(rw["ryo"]), items=items)
            if rw["levels"]: txt += "\n" + s.t("bt.levelup", level=rw["level"])
        b = s.g.db.one("SELECT enemy_id FROM battles WHERE id=?", (r["battle_id"],))
        kind = s.c.enemies[b["enemy_id"]]["kind"]
        return Screen(txt, [[Button("🔁 " + s.t("bt.again"), f"bi:{b['enemy_id']}:{kind}:0")],
                            [Button(ICON["back"] + " " + s.t("ui.menu"), "m")]], s.img(C.battle, st, loc(st["units"]["enemy"]["name"], "en"), st["round"]))

    # ---- jutsu --------------------------------------------------------
    def jdesc(s, j, ch):
        src = s.t("jt.src_trainer", cost=fmt(j["learn"]["trainer"])) if "trainer" in j["learn"] else s.t("jt.src_scroll", scroll=s.n(s.c.items[j["learn"]["scroll"]]["n"]))
        return s.t("jt.text", name=s.n(j["n"]), el=s.t("el." + j["element"]), rarity=s.t("rarity." + j["rarity"]),
                   power=j["power"], cost=j["cost"], cd=j["cd"], level=j["min_level"], age=j["min_age"] or "—",
                   eff=s.eff_text(j["effect"]), desc=s.n(j["d"]), src=src)

    def r_jt(s, what, arg="0", extra="0"):
        v = s.view(); cid = v["id"]
        if what == "l":
            known = s.g.jutsu.learned(cid); chunk, p, pages = s.page(known, int(arg))
            rows = [[Button(f"{ICON[s.c.jutsu[j]['element']]} {s.n(s.c.jutsu[j]['n'])}", f"jt:v:{j}:{p}")] for j in chunk]
            rows += s.pager("jt:l", p, pages)
            rows.append([Button("🎓 " + s.t("jt.trainer"), "jt:t:0")])
            rows.append(s.nav("m", f"jt:l:{p}"))
            return Screen(s.t("jt.list", n=len(known)), rows)
        if what == "t":
            lst = s.g.jutsu.learnable(cid); chunk, p, pages = s.page(lst, int(arg)); rows = []
            for j, why in chunk:
                lab = f"{ICON[j['element']]} {s.n(j['n'])} · {fmt(j['learn']['trainer'])}💰"
                rows.append([Button((ICON["lock"] + " " if why else "") + lab, f"jt:v:{j['id']}:t{p}")])
            rows += s.pager("jt:t", p, pages); rows.append(s.nav("jt:l:0", f"jt:t:{p}"))
            return Screen(s.t("jt.trainer_title"), rows)
        if what == "v":
            j = s.g.jutsu.d(arg); known = arg in s.g.jutsu.learned(cid)
            back = f"jt:t:{arg and extra[1:]}" if extra.startswith("t") else f"jt:l:{extra}"
            rows = []
            if not known:
                why = s.g.jutsu.check(v, arg); tr = j["learn"].get("trainer")
                if tr is None: rows.append([s.dis(s.t("jt.learn"), "needs_scroll")])
                elif why: rows.append([s.dis(s.t("jt.learn"), why, j["min_level"] if why != "age_too_low" else j["min_age"])])
                else: rows.append([Button("🎓 " + s.t("jt.learn"), f"jt:lx:{arg}:{extra}")])
            rows.append(s.nav(back, f"jt:v:{arg}:{extra}"))
            return Screen(s.jdesc(j, v) + ("\n\n✅ " + s.t("jt.known") if known else ""), rows, s.img(C.jutsu, j))
        if what == "lx":
            j = s.g.jutsu.d(arg); cost = j["learn"].get("trainer", 0)
            return s.confirm(s.t("jt.confirm", name=s.n(j["n"]), cost=fmt(cost)), f"jt:ln:{arg}:{extra}", f"jt:v:{arg}:{extra}")
        if what == "ln":
            s.g.jutsu.learn(cid, arg, "trainer")
            r = s.r_jt("v", arg, extra); r.alert = s.t("jt.learned", name=s.n(s.c.jutsu[arg]["n"])); return r
        return Screen(None, alert=s.t("ui.unknown"))

    # ---- inventory ----------------------------------------------------
    def iname(s, r):
        it = s.c.items[r["item_id"]]
        return f"{'✅' if r['equipped'] else ICON[it['rarity']]} {s.n(it['n'])}{' +%d' % r['upgrade'] if r['upgrade'] else ''}" + (f" ×{r['qty']}" if r["qty"] > 1 else "")

    def r_iv(s, what, arg="0", p="0", extra="0", extra2="0"):
        v = s.view(); cid = v["id"]; inv = s.g.inventory
        if what == "l":
            rows_ = inv.list(cid); chunk, pg, pages = s.page(rows_, int(arg))
            rows = [[Button(s.iname(r), f"iv:v:{r['id']}:{pg}")] for r in chunk]
            rows += s.pager("iv:l", pg, pages); rows.append(s.nav("m", f"iv:l:{pg}"))
            return Screen(s.t("iv.title", n=len(rows_), ryo=fmt(v["ryo"])), rows)
        r = inv.row(cid, int(arg)) if what not in ("l",) else None
        it = s.c.items[r["item_id"]]; back = f"iv:l:{p}"
        if what == "v":
            return s.item_view(v, r, it, p)
        if what == "eq": inv.equip(cid, r["id"]); return s.item_view(v, r, it, p, s.t("iv.equipped"))
        if what == "un": inv.unequip(cid, r["id"]); return s.item_view(v, r, it, p, s.t("iv.unequipped"))
        if what == "cu": return s.confirm(s.t("iv.confirm_use", name=s.n(it["n"])), f"iv:use:{arg}:{p}:{r['qty']}", f"iv:v:{arg}:{p}")
        if what == "use":
            if r["qty"] != int(extra): raise GameError("stale_button")
            res = inv.use(cid, r["id"])
            msg = s.t("iv.used_heal", hp=res["hp"], chakra=res["chakra"]) if res["kind"] == "consumable" else s.t("jt.learned", name=s.n(s.c.jutsu[res["jutsu"]]["n"]))
            left = s.g.db.one("SELECT 1 x FROM inventory WHERE id=?", (r["id"],))
            if not left: o = s.r_iv("l", p); o.alert = msg; return o
            return s.item_view(v, inv.row(cid, r["id"]), it, p, msg)
        if what == "ux":
            step = inv.upgrade_info(r)
            mats = ", ".join(f"{s.n(s.c.items[m]['n'])} ×{q}" for m, q in step["mats"].items())
            return s.confirm(s.t("iv.confirm_up", name=s.n(it["n"]), lvl=r["upgrade"] + 1, ryo=fmt(step["ryo"]), mats=mats, chance=int(step["chance"] * 100)),
                             f"iv:up:{arg}:{p}:{r['upgrade']}", f"iv:v:{arg}:{p}")
        if what == "up":
            if r["upgrade"] != int(extra): raise GameError("stale_button")
            res = inv.upgrade(cid, r["id"])
            return s.item_view(v, inv.row(cid, r["id"]), it, p, s.t("iv.up_ok" if res["success"] else "iv.up_fail", lvl=res["level"]))
        if what == "sx":
            q = int(extra)
            return s.confirm(s.t("iv.confirm_sell", name=s.n(it["n"]), qty=q, ryo=fmt(s.g.economy.sell_value(it["id"]) * q)),
                             f"iv:sell:{arg}:{p}:{q}:{r['qty']}", f"iv:v:{arg}:{p}")
        if what == "sell":
            q = int(extra)
            if r["qty"] != int(extra2): raise GameError("stale_button")      # repeated click on a stale confirm button
            gained = s.g.economy.sell(cid, r["id"], q)
            left = s.g.db.one("SELECT 1 x FROM inventory WHERE id=?", (r["id"],))
            msg = s.t("iv.sold", ryo=fmt(gained))
            if not left: o = s.r_iv("l", p); o.alert = msg; return o
            return s.item_view(v, inv.row(cid, r["id"]), it, p, msg)
        return Screen(None, alert=s.t("ui.unknown"))

    def item_view(s, v, r, it, p, alert=None):
        inv = s.g.inventory; per = s.g.cfg["upgrade"]["per_level_bonus"]
        stats = ", ".join(f"{s.t('stat.' + k)} +{round(x * (1 + per * r['upgrade']), 1):g}" for k, x in it["stats"].items()) or "—"
        use = ""
        if it["type"] == "consumable":
            dh, dc = inv.consumable_effect(v["id"], it["id"]); use = s.t("iv.use_heal", hp=dh, chakra=dc)
        elif it["type"] == "scroll": use = s.t("iv.use_scroll", name=s.n(s.c.jutsu[it["effect"]["learn_jutsu"]]["n"]))
        txt = s.t("iv.text", name=s.n(it["n"]) + (f" +{r['upgrade']}" if r["upgrade"] else ""), type=s.t("type." + it["type"]),
                  rarity=s.t("rarity." + it["rarity"]), stats=stats, level=it["min_level"], value=fmt(it["value"]),
                  sell=fmt(s.g.economy.sell_value(it["id"])), qty=r["qty"], use=use)
        b = s.B; rows = []; pid = f"{r['id']}:{p}"
        if it["type"] in ("weapon", "armor"):
            if r["equipped"]: rows.append([b("🧷 " + s.t("iv.unequip"), f"iv:un:{pid}")])
            elif v["level"] < it["min_level"]: rows.append([s.dis(s.t("iv.equip"), "level_too_low", it["min_level"])])
            else: rows.append([b("🧷 " + s.t("iv.equip"), f"iv:eq:{pid}")])
            rows.append([b("🔨 " + s.t("iv.upgrade"), f"iv:ux:{pid}")] if inv.upgrade_info(r) else [s.dis(s.t("iv.upgrade"), "max_upgrade")])
        if it["type"] == "consumable": rows.append([b("🧪 " + s.t("iv.use"), f"iv:use:{pid}:{r['qty']}")])
        if it["type"] == "scroll": rows.append([b("📜 " + s.t("iv.use_btn"), f"iv:cu:{pid}")])
        if s.g.economy.sell_value(it["id"]) <= 0: rows.append([s.dis(s.t("iv.sell"), "not_sellable")])
        elif r["equipped"]: rows.append([s.dis(s.t("iv.sell"), "item_equipped")])
        else:
            sr = [b("💰 " + s.t("iv.sell_one"), f"iv:sx:{pid}:1")]
            if r["qty"] > 1: sr.append(b("💰 " + s.t("iv.sell_all"), f"iv:sx:{pid}:{r['qty']}"))
            rows.append(sr)
        rows.append(s.nav(f"iv:l:{p}", f"iv:v:{pid}"))
        return Screen(txt, rows, s.img(C.item, it, r["upgrade"]), alert)

    # ---- shop ---------------------------------------------------------
    def r_sh(s, what, arg="0", q="1"):
        v = s.view(); cid = v["id"]
        if what == "l":
            lst = sorted(s.g.economy.shop_list(), key=lambda i: (i["shop"], i["id"])); chunk, p, pages = s.page(lst, int(arg))
            rows = [[Button(f"{ICON[i['rarity']]} {s.n(i['n'])} · {fmt(s.g.economy.price(cid, i['id']))}💰", f"sh:i:{i['id']}:{p}")] for i in chunk]
            rows += s.pager("sh:l", p, pages); rows.append(s.nav("m", f"sh:l:{p}"))
            return Screen(s.t("sh.title", ryo=fmt(v["ryo"])), rows)
        if what in ("i", "b"):
            alert = None; p = q if what == "i" else "0"
            if what == "b":
                cost = s.g.economy.buy(cid, arg, int(q)); alert = s.t("sh.bought", cost=fmt(cost)); p = "0"
                v = s.view()
            it = s.g.items.d(arg); price = s.g.economy.price(cid, arg)
            stats = ", ".join(f"{s.t('stat.' + k)} +{x}" for k, x in it["stats"].items()) or "—"
            txt = s.t("sh.item", name=s.n(it["n"]), type=s.t("type." + it["type"]), rarity=s.t("rarity." + it["rarity"]),
                      stats=stats, level=it["min_level"], price=fmt(price), ryo=fmt(v["ryo"]), own=s.g.inventory.count(cid, arg))
            row = []
            for n_ in (1, 5):
                row.append(Button(f"🛒 ×{n_} ({fmt(price*n_)})", f"sh:b:{arg}:{n_}") if v["ryo"] >= price * n_ else s.dis(f"×{n_} ({fmt(price*n_)})", "not_enough_ryo", price * n_))
            return Screen(txt, [row, s.nav("sh:l:0", f"sh:i:{arg}:0")], s.img(C.item, it), alert)
        return Screen(None, alert=s.t("ui.unknown"))

    # ---- missions -----------------------------------------------------
    def r_ms(s, what, arg=None):
        v = s.view(); cid = v["id"]; M = s.g.missions
        if what == "l":
            rows = []
            for m in M.visible(v):
                st = M.status(cid, m["id"])
                mark = {"available": "▶", "active": "⏳", "ready": "✅", "cooldown": "⏲", "done": "✔", "locked": ICON["lock"]}[st["state"]]
                rows.append([Button(f"{mark} {s.n(m['n'])}" + (" 🏯" if m["village"] else ""), f"ms:v:{m['id']}")])
            rows.append(s.nav("m", "ms:l"))
            return Screen(s.t("ms.title"), rows)
        if what in ("s", "c"):
            if what == "s": M.start(cid, arg); note = s.t("ms.started")
            else:
                res = M.claim(cid, arg)
                note = s.t("ms.claimed", ryo=fmt(res["ryo"]), xp=res["xp"]) + (" " + s.t("bt.levelup", level=res["level"]) if res["levels"] else "")
            o = s.r_ms("v", arg); o.alert = note; return o
        if what == "v":
            m = M.d(arg); st = M.status(cid, arg); r = m["reward"]
            items = ", ".join(f"{s.n(s.c.items[i]['n'])} ×{q}" for i, q in r["items"].items()) or "—"
            jt = ", ".join(s.n(s.c.jutsu[j]["n"]) for j in r["jutsu"]) or "—"
            state = s.t("ms.state_" + st["state"], secs=fmt_time(st.get("secs", 0)), level=st.get("level", 0))
            txt = s.t("ms.text", name=s.n(m["n"]), level=m["level_req"], dur=fmt_time(m["duration_min"] * 60 * s.g.cfg["time_scale"]),
                      ryo=fmt(r["ryo"]), xp=r["xp"], items=items, jutsu=jt, state=state)
            if st["state"] == "available":
                act = M.active_mission(cid)
                btn = s.dis(s.t("ms.start"), "mission_active") if act else Button("▶ " + s.t("ms.start"), f"ms:s:{arg}")
            elif st["state"] == "ready": btn = Button("🎁 " + s.t("ms.claim"), f"ms:c:{arg}")
            elif st["state"] == "locked": btn = s.dis(s.t("ms.start"), "level_too_low", st["level"])
            elif st["state"] in ("active", "cooldown"): btn = s.dis(s.t("ms.start"), "mission_" + st["state"], st["secs"])
            else: btn = s.dis(s.t("ms.start"), "mission_done")
            return Screen(txt, [[btn], s.nav("ms:l", f"ms:v:{arg}")])
        return Screen(None, alert=s.t("ui.unknown"))

    # ---- village / ranking -------------------------------------------
    def r_vl(s):
        v = s.view(); vil = s.c.villages[v["village_id"]]
        members = s.g.villages.member_count(vil["id"]); top = s.g.villages.ranking(vil["id"], 5)
        pos = s.g.villages.position(v)
        txt = s.t("vl.text", name=s.n(vil["n"]), kage=s.n(vil["kage"]), deputy=s.n(vil["deputy"]), members=members,
                  pos=pos, perk=s.n(vil["perk_text"]),
                  top="\n".join(f"{i+1}. {r['name']} — Lv {r['level']}" for i, r in enumerate(top)))
        rows = [[Button("📜 " + s.t("m.missions"), "ms:l"), Button("🏆 " + s.t("m.ranking"), "rk:v")], s.nav("m", "vl")]
        return Screen(txt, rows, s.img(C.village, vil, members, pos, top))

    def r_rk(s, scope="g"):
        v = s.view()
        rows_ = s.g.villages.ranking(v["village_id"] if scope == "v" else None, 10)
        vil = s.c.villages[v["village_id"]]
        title = s.n(vil["n"]) if scope == "v" else s.t("rk.global")
        txt = s.t("rk.title", scope=title) + "\n" + "\n".join(
            f"{i+1}. {r['name']} — Lv {r['level']} · {s.n(s.c.races[r['race_id']]['n'])}" for i, r in enumerate(rows_))
        other = "g" if scope == "v" else "v"
        return Screen(txt, [[Button("🔀 " + s.t("rk.global" if scope == "v" else "rk.village"), f"rk:{other}")], s.nav("m", f"rk:{scope}")],
                      s.img(C.ranking, rows_, "KageVerse Ranking", s.c))

    # ---- admin (operator tooling; not part of gameplay) --------------
    def admin(s, text):
        if s.u["user_id"] not in s.ctl.admin_ids: return Screen(s.t("err.not_admin"))
        p = text.split()
        try:
            if p[0] == "/admin_ryo":
                ch = s.g.db.one("SELECT id FROM characters WHERE name=?", (p[1],)); s.g.economy.earn(ch["id"], int(p[2]), "admin")
            elif p[0] == "/admin_item":
                ch = s.g.db.one("SELECT id FROM characters WHERE name=?", (p[1],)); s.g.inventory.add(ch["id"], p[2], int(p[3]))
            else: return Screen(s.t("ui.unknown"))
            s.g.log.write(ch["id"], "admin", by=s.u["user_id"], cmd=text)
        except (IndexError, ValueError, TypeError, GameError):
            return Screen(s.t("ui.unknown"))
        return Screen("OK")
