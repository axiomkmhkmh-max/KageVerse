"""Phase 2/3 UI: cinder eye, great beasts, world bosses, PvP, government, wars, outlaw bands, reward box.
Subclasses the phase-1 controller; every button maps to a real service call. Cross-player events (challenges,
round results, war attacks) are returned as `screen.notify = [(user_id, Screen), ...]` for the adapter to push."""
import json
from ..services import GameError
from ..content import loc
from ..i18n import t as _t
from .controller import Controller, _View, Screen, Button
from .design import ICON, bar, fmt, fmt_time

STATUS_ICON = {"alive": "⚔️", "sealing": "🔓", "hidden": "💤", "hosted": "🐾"}
AWAIT = ("await_pvp", "await_band", "await_binvite")

class Controller23(Controller):
    def handle_command(self, user_id, username, text):
        try: u = self.g.players.ensure(user_id, username)
        except GameError: return Screen(_t("fa", "err.banned"))
        return View23(self, u).command((text or "").strip())

    def handle_callback(self, user_id, username, data):
        try: u = self.g.players.ensure(user_id, username)
        except GameError: return Screen(None, alert=_t("fa", "err.banned"))
        return View23(self, u).callback(data)

    def view_for(self, user_id): return View23(self, self.g.players.get(user_id))

    def sweep(self):
        """Background tick: resolves overdue PvP rounds. Returns [(user_id, Screen)] notifications."""
        out = []
        for bid, r in self.g.pvp.sweep():
            b = self.g.db.one("SELECT * FROM pvp_battles WHERE id=?", (bid,))
            for cid in (b["a_id"], b["b_id"]):
                uid = self.g.chars.get(cid)["user_id"]
                out.append((uid, self.view_for(uid).pvp_after(b, r)))
        return out

class View23(_View):
    # ---- helpers ----------------------------------------------------------------------------
    def char(s): return s.g.chars.require_active(s.u["user_id"])
    def other(s, uid): return View23(s.ctl, s.g.players.get(uid))
    def push(s, scr, *notes):
        scr.notify = [x for x in notes if x]; return scr
    def menu_btn(s): return [Button(ICON["back"] + " " + s.t("ui.menu"), "m")]
    def cname(s, cid):
        c = s.g.chars.get(cid); return c["name"] if c else "?"
    def vname(s, vid): return s.n(s.c.villages[vid]["n"]) if vid in s.c.villages else "?"
    def iname_(s, it, q=None): return s.n(s.c.items[it]["n"]) + (f" ×{q}" if q else "")
    def items_text(s, items): return ", ".join(s.iname_(i, q) for i, q in (items or {}).items()) or "—"
    def payload_text(s, p):
        parts = []
        if p.get("ryo"): parts.append(f"💰 {fmt(p['ryo'])}")
        if p.get("xp"): parts.append(f"✨ {fmt(p['xp'])}")
        if p.get("items"): parts.append(s.items_text(p["items"]))
        return " · ".join(parts) or "—"
    def req_lines(s, cid, req):
        g = s.g; ch = g.chars.get(cid); L = []
        def add(ok, text): L.append(("✅ " if ok else "❌ ") + text)
        if req.get("level"): add(ch["level"] >= req["level"], s.t("rq.level", n=req["level"]))
        if req.get("age"): add(g.chars.age(ch) >= req["age"], s.t("rq.age", n=req["age"]))
        if req.get("ryo"): add(ch["ryo"] >= req["ryo"], s.t("rq.ryo", n=fmt(req["ryo"])))
        for it, q in req.get("items", {}).items():
            have = g.inventory.count(cid, it); add(have >= q, s.t("rq.item", name=s.n(s.c.items[it]["n"]), have=have, need=q))
        known = set(g.jutsu.learned(cid))
        for j in req.get("jutsu", []): add(j in known, s.t("rq.jutsu", name=s.n(s.c.jutsu[j]["n"])))
        for m in req.get("missions", []):
            r = g.db.one("SELECT completed FROM missions_state WHERE char_id=? AND mission_id=?", (cid, m))
            add(bool(r and r["completed"]), s.t("rq.mission", name=s.n(s.c.missions[m]["n"])))
        return "\n".join(L)
    def ab_line(s, aid):
        a = s.c.abilities[aid]
        return f"• {s.n(a['n'])} — {a['cost']}🔵 · CD {a['cd']}\n   {s.n(a['d'])}"

    def err(s, e):
        p = dict(e.params)
        for k, src in (("jutsu", s.c.jutsu), ("mission", s.c.missions)):
            if k in p and p[k] in src: p[k] = s.n(src[p[k]]["n"])
        return super().err(GameError(e.code, **p))

    # ---- entry points -------------------------------------------------------------------------
    def command(s, text):
        st = s.u["state"]
        if st in AWAIT:
            s.g.players.set_state(s.u["user_id"], None)
            if text and not text.startswith("/"):
                try:
                    if st == "await_pvp": return s.do_challenge(text)
                    if st == "await_band": return s.do_band_create(text)
                    return s.do_band_invite(text)
                except GameError as e:
                    return Screen(s.err(e), [s.menu_btn()])
        return super().command(text)

    def menu(s):
        scr = super().menu(); ch = s.char(); b = s.B; n = s.g.rewards.count(ch["id"])
        second = [b("🐾 " + s.t("m.beast"), "bj:v"), b("🏴 " + s.t("m.band"), "bd:h")]
        if ch["race_id"] == s.c.eyes.get("race"): second.insert(0, b("👁 " + s.t("m.eye"), "ey:v"))
        pa = s.g.pvp.active(ch["id"])
        top = [[b("⚔️ " + s.t("pv.resume"), f"pv:b:{pa['id']}")]] if pa else []
        scr.buttons[-1:-1] = top + [[b("🌍 " + s.t("m.world"), "wb:l:0"), b("🥊 " + s.t("m.pvp"), "pv:h")], second,
                                    [b("📦 " + s.t("m.rewards") + (f" ({n})" if n else ""), "rw:l:0")]]
        return scr

    def r_vl(s):
        v = s.view()
        if v["rogue"]: return s.rogue_hub(v)
        scr = super().r_vl()
        scr.buttons.insert(1, [Button("🏛 " + s.t("gv.title"), "gv:h"), Button("🚩 " + s.t("wr.title"), "wr:l")])
        return scr

    def rogue_hub(s, v):
        left = max(0, v["rogue_ts"] + s.g.content.social["village"]["defect_lock_h"] * 3600 - s.g.now())
        txt = s.t("rg.text", village=s.vname(v["village_id"]), status=s.t("rg.traitor" if v["traitor"] else "rg.expelled"), lock=fmt_time(left))
        rows = [[Button("🏴 " + s.t("m.band"), "bd:h"), Button("📜 " + s.t("m.missions"), "ms:l")],
                [Button("🕊 " + s.t("gv.defect"), "gv:df")], s.nav("m", "vl")]
        return Screen(txt, rows)

    # ---- missions: treason confirmation ------------------------------------------------------------
    def r_ms(s, what, arg=None, ok=None):
        if what == "s" and arg in s.c.missions and s.c.missions[arg].get("treason") and ok != "ok":
            return s.confirm(s.t("ms.treason_warn"), f"ms:s:{arg}:ok", f"ms:v:{arg}")
        scr = super().r_ms(what, arg)
        if what == "c" and arg in s.c.missions and s.c.missions[arg].get("treason"):
            return s.rogue_hub(s.view())
        return scr

    # ================================ combat additions ================================================
    def render_events(s, st, events):
        U = st["units"]
        def nm(uid): return s.n(U[uid]["name"])
        def sk(uid, sid): return s.n(U[uid]["skills"][sid]["n"]) if sid and sid in U[uid]["skills"] else ""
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
            elif k == "cost": out.append(s.t("ev.cost", a=nm(e["a"]), dmg=e["dmg"]))
            elif k == "drain": out.append(s.t("ev.drain", a=nm(e["a"]), hp=e["hp"]))
            elif k == "reflect": out.append(s.t("ev.reflect", a=nm(e["a"]), t=nm(e["t"]), dmg=e["dmg"]))
            elif k == "cleanse": out.append(s.t("ev.cleanse", t=nm(e["t"]), hp=e["hp"]))
            elif k == "down": out.append(s.t("ev.down", t=nm(e["t"])))
        return "\n".join(out[-8:])

    def skills_screen(s, p, pre, special, pg, back):
        sk = sorted((k, v) for k, v in p["skills"].items() if (k not in s.c.jutsu) == special)
        chunk, pg, pages = s.page(sk, pg); rows = []
        for sid, k in chunk:
            label = f"{ICON.get(k['element'] or '', '✨')} {s.n(k['n'])} · {k['cost']}🔵"
            if p["cds"].get(sid, 0) > 0: rows.append([s.dis(label, "skill_cooldown", p["cds"][sid])])
            elif p["chakra"] < k["cost"]: rows.append([s.dis(label, "no_chakra", k["cost"])])
            else: rows.append([Button(label, pre + "s:" + sid)])
        rows += s.pager(pre + ("sp" if special else "j"), pg, pages); rows.append(s.nav(back))
        return Screen(s.t("bt.pick_special" if special else "bt.pick_jutsu"), rows)

    def battle_screen(s, b, events=None, alert=None):
        scr = super().battle_screen(b, events, alert)
        p = s.g.combat.state(b)["units"]["player"]; pre = f"bt:{b['id']}:{b['turn']}:"
        sp = [k for k in p["skills"] if k not in s.c.jutsu]
        usable = [k for k in sp if p["cds"].get(k, 0) <= 0 and p["chakra"] >= p["skills"][k]["cost"]]
        scr.buttons[1][2] = Button("✨ " + s.t("bt.special"), pre + "sp:0") if usable else s.dis(s.t("bt.special"), "no_special")
        return scr

    def r_bt(s, bid, turn, what, arg=None, arg2=None):
        if what in ("j", "sp"):
            uid = s.u["user_id"]; b = s.g.combat.get_for(uid, int(bid))
            if b["status"] != "active": return s.menu()
            if b["turn"] != int(turn): return s.battle_screen(b, alert=s.t("err.stale_button"))
            p = s.g.combat.state(b)["units"]["player"]; pre = f"bt:{bid}:{turn}:"
            return s.skills_screen(p, pre, what == "sp", int(arg or 0), pre + "v")
        return super().r_bt(bid, turn, what, arg, arg2)

    def battle_result(s, r):
        if not r.get("raid"): return super().battle_result(r)
        rd = r["raid"]; w = s.c.worldbosses[rd["boss"]]
        txt = s.t("wb.result", boss=s.n(w["n"]), dealt=fmt(rd["dealt"]), hp=fmt(rd["hp"]), max=fmt(w["stats"]["hp"]))
        if rd["killed"]: txt += "\n\n🏆 " + s.t("wb.killed")
        txt += "\n\n" + s.render_events(r["state"], r["events"])
        return Screen(txt, [[Button("🌍 " + s.t("wb.back"), f"wb:i:{rd['boss']}:0")], s.menu_btn()])

    # ================================ cinder eye ======================================================
    def r_ey(s, what="v", arg=None):
        v = s.view(); cid = v["id"]; E = s.g.eyes
        if not E.eligible(v): return Screen(None, alert=s.t("err.eye_clan_only"))
        S = s.c.eyes["stages"]; P = s.c.eyes["patterns"]
        if what == "a":
            d = E.advance(cid, arg)
            o = s.r_ey("v"); o.alert = s.t("ey.advanced", name=s.n(d["n"])); return o
        if what == "pi":
            pt = P[arg]; d = E.next_def(cid)
            ab = "\n".join(s.ab_line(a) for a in pt["abilities"])
            txt = s.t("ey.pattern", name=s.n(pt["n"]), desc=s.n(pt["d"]), abilities=ab, req=s.req_lines(cid, d["req"]) + "\n" + s.req_lines(cid, pt["req"]))
            ok = not E.unmet(cid, arg)
            btn = Button("✨ " + s.t("ey.advance"), f"ey:a:{arg}") if ok else s.dis(s.t("ey.advance"), E.unmet(cid, arg)[0][0])
            return Screen(txt, [[btn], s.nav("ey:v", f"ey:pi:{arg}")])
        st, pat = E.stage(cid)
        cur = s.n(S[st - 1]["n"]) if st else s.t("ey.none")
        b = E.bonuses(cid)
        txt = s.t("ey.text", stage=cur, pattern=s.n(P[pat]["n"]) if pat else "—", crit=int(b["crit"] * 100), dodge=int(b["dodge"] * 100),
                  atk=int(round((b["atk_mult"] - 1) * 100)))
        ab = [s.ab_line(a) for a in E.abilities(cid)]
        if ab: txt += "\n\n" + s.t("ey.abilities") + "\n" + "\n".join(ab)
        if E.eternal(cid): txt += "\n\n♾ " + s.t("ey.eternal_note")
        rows = []; d = E.next_def(cid)
        if d:
            txt += "\n\n" + s.t("ey.next", name=s.n(d["n"]), desc=s.n(d["d"]), req=s.req_lines(cid, d["req"]))
            if d.get("needs_pattern"):
                rows.append([Button("🔮 " + s.t("ey.pick_pattern"), "ey:p")])
            else:
                un = E.unmet(cid)
                rows.append([Button("✨ " + s.t("ey.advance"), "ey:a") if not un else s.dis(s.t("ey.advance"), un[0][0])])
        else: txt += "\n\n" + s.t("ey.max")
        if what == "p" and d and d.get("needs_pattern"):
            rows = [[Button("🔮 " + s.n(pt["n"]), f"ey:pi:{pid}")] for pid, pt in P.items()]
            return Screen(s.t("ey.choose"), rows + [s.nav("ey:v")])
        rows.append(s.nav("m", "ey:v"))
        return Screen(txt, rows)

    # ================================ great beasts ====================================================
    def r_bj(s, what="v", arg=None):
        v = s.view(); cid = v["id"]; Bs = s.g.beasts; cfg = Bs.cfg
        if what == "t":
            gain = Bs.train(cid); o = s.r_bj("v"); o.alert = s.t("bj.trained", n=gain); return o
        if what == "u":
            d = Bs.upgrade(cid); o = s.r_bj("v"); o.alert = s.t("bj.upgraded", name=s.n(d["n"])); return o
        if what == "xc":
            return s.confirm(s.t("bj.confirm_extract", hours=cfg["extract_lock_hours"]), "bj:x", "bj:v")
        if what == "x":
            Bs.extract(cid); o = s.r_bj("v"); o.alert = s.t("bj.extracted", hours=cfg["extract_lock_hours"]); return o
        h = Bs.host(cid)
        if not h:
            lock = Bs.lock_secs(cid)
            txt = s.t("bj.none") + ("\n\n" + s.t("bj.locked", secs=fmt_time(lock)) if lock else "")
            return Screen(txt, [[Button("🌍 " + s.t("m.world"), "wb:l:0")], s.nav("m", "bj:v")])
        w = s.c.worldbosses[h["beast_id"]]; stage = cfg["stages"][h["stage"]]
        bb = Bs.bonuses(cid)
        txt = s.t("bj.text", name=s.n(w["n"]), el=s.t("el." + w["element"]), stage=s.n(stage["n"]), mastery=bar(h["mastery"], 100), m=h["mastery"],
                  atk=int(round((bb["atk_mult"] - 1) * 100)), hp=int(round((bb["hp_mult"] - 1) * 100)), chakra=int(round((bb["chakra_mult"] - 1) * 100)))
        ab = [f"• {s.n(s.c.abilities[a]['n'])} — {s.c.abilities[a]['cost']}🔵 · CD {s.c.abilities[a]['cd']}" for a in Bs.abilities(cid)]
        if ab: txt += "\n\n" + s.t("bj.abilities") + "\n" + "\n".join(ab)
        rows = [[Button("🏋 " + s.t("bj.train"), "bj:t")]]
        sr = Bs.stage_req(cid)
        if sr:
            d, req, mastery = sr
            m_ok = h["mastery"] >= mastery
            txt += "\n\n" + s.t("bj.next", name=s.n(d["n"]), req=("✅ " if m_ok else "❌ ") + s.t("rq.mastery", n=mastery) + "\n" + s.req_lines(cid, req))
            un = s.g.req.unmet(cid, req)
            rows.append([Button("⬆️ " + s.t("bj.upgrade"), "bj:u") if (m_ok and not un) else s.dis(s.t("bj.upgrade"), "need_mastery" if not m_ok else un[0][0], mastery if not m_ok else 0)])
        rows.append([Button("🩸 " + s.t("bj.extract"), "bj:xc")])
        rows.append(s.nav("m", "bj:v"))
        return Screen(txt, rows)

    # ================================ world bosses ====================================================
    def r_wb(s, what, arg="0", p="0"):
        v = s.view(); cid = v["id"]; R = s.g.raids
        if what == "l":
            lst = R.list(); chunk, pg, pages = s.page(lst, int(arg)); rows = []
            for d, r in chunk:
                rows.append([Button(f"{STATUS_ICON[r['status']]} {s.n(d['n'])} · Lv {d['level_req']}" + (" 🐾" if d["kind"] == "beast" else " 👑"), f"wb:i:{d['id']}:{pg}")])
            rows += s.pager("wb:l", pg, pages); rows.append(s.nav("m", f"wb:l:{pg}"))
            return Screen(s.t("wb.title"), rows)
        if what == "g":
            b = R.start(s.u["user_id"], arg); return s.battle_screen(b)
        if what == "s":
            res = s.g.beasts.seal(cid, arg)
            o = s.r_wb("i", arg, p)
            o.alert = s.t("bj.seal_ok" if res["success"] else "bj.seal_fail", chance=int(res["chance"] * 100)); return o
        d = R.d(arg); r = R.tick(arg); now = s.g.now(); rules = d["rules"]
        mine = R.my_dmg(cid, arg, r["cycle"])
        stxt = {"alive": s.t("wb.st_alive") + (" " + s.t("wb.ends", secs=fmt_time(r["ends_at"] - now)) if r["ends_at"] else ""),
                "hidden": s.t("wb.st_hidden", secs=fmt_time(r["spawn_at"] - now)),
                "sealing": s.t("wb.st_sealing", secs=fmt_time((r["ends_at"] or now) - now)),
                "hosted": s.t("wb.st_hosted")}[r["status"]]
        top = "\n".join(f"{i+1}. {x['name']} — {fmt(x['dmg'])}" for i, x in enumerate(R.top(arg, r["cycle"]))) or "—"
        drops = ", ".join(f"{s.iname_(x['item'])} ({x['chance']*100:g}%)" for x in d["drops"])
        st = d["stats"]
        txt = s.t("wb.info", name=s.n(d["n"]), kind=s.t("wb.kind_" + d["kind"]), desc=s.n(d["d"]), loc=s.n(d["location"]), level=d["level_req"],
                  hpbar=bar(r["hp"], r["max_hp"]), hp=fmt(r["hp"]), max=fmt(r["max_hp"]), status=stxt, atk=st["atk"], df=st["def"], spd=st["spd"],
                  mine=fmt(mine["dmg"]), tries=f"{mine['attempts']}/{rules['attempts_per_cycle']}", cap=int(rules["slice_cap_pct"] * 100),
                  top=top, drops=drops)
        reason, prm = R.availability(cid, arg)
        rows = [[s.dis(s.t("wb.fight"), reason, prm.get("level", prm.get("secs", 0))) if reason else Button("⚔️ " + s.t("wb.fight"), f"wb:g:{arg}")]]
        if d["kind"] == "beast" and r["status"] == "sealing":
            if s.g.beasts.host(cid): rows.append([s.dis(s.t("bj.seal"), "beast_already")])
            elif not R.eligible(cid, arg, r["cycle"]): rows.append([s.dis(s.t("bj.seal"), "seal_not_eligible")])
            else: rows.append([Button("🔮 " + s.t("bj.seal"), f"wb:s:{arg}:{p}")])
        rows.append(s.nav(f"wb:l:{p}", f"wb:i:{arg}:{p}"))
        return Screen(txt, rows)

    # ================================ rewards box =====================================================
    def r_rw(s, what="l", arg="0"):
        cid = s.view()["id"]; W = s.g.rewards
        if what in ("c", "ca"):
            if what == "c": res = W.claim(cid, int(arg)); msg = s.t("rw.claimed", text=s.payload_text(res))
            else:
                t_ = W.claim_all(cid); msg = s.t("rw.claimed", text=s.payload_text(t_))
            o = s.r_rw("l"); o.alert = msg; return o
        rows_ = W.pending(cid); chunk, pg, pages = s.page(rows_, int(arg) if what == "l" else 0); rows = []
        for r in chunk:
            src = r["source"].split(":")[0]; label = s.t("rw.src_" + src)
            if src == "boss" and r["source"].split(":")[1] in s.c.worldbosses: label = s.n(s.c.worldbosses[r["source"].split(":")[1]]["n"])
            rows.append([Button(f"🎁 {label} · {s.payload_text(r['payload'])}"[:60], f"rw:c:{r['id']}")])
        if len(rows_) > 1: rows.append([Button("🎁 " + s.t("rw.claim_all"), "rw:ca")])
        rows += s.pager("rw:l", pg, pages); rows.append(s.nav("m", "rw:l:0"))
        return Screen(s.t("rw.title", n=len(rows_)), rows)

    # ================================ PvP ==========================================================
    def r_pv(s, what="h", *a):
        v = s.char(); cid = v["id"]; P = s.g.pvp
        if what == "h": return s.pvp_hub(v)
        if what == "n":
            s.g.players.set_state(s.u["user_id"], "await_pvp")
            return Screen(s.t("pv.ask_name"), [[Button(ICON["back"] + " " + s.t("ui.cancel"), "pv:h")]])
        if what == "in":
            rows = []
            for c in P.inbox(cid):
                rows.append([Button(f"✅ {c['name']} (Lv {c['level']})", f"pv:ac:{c['id']}"), Button("❌", f"pv:dc:{c['id']}")])
            rows.append(s.nav("pv:h", "pv:in"))
            return Screen(s.t("pv.inbox"), rows)
        if what == "ac":
            b = P.accept(cid, int(a[0])); ch = s.g.db.one("SELECT user_id FROM characters WHERE id=?", (b["a_id"],))
            note = s.other(ch["user_id"]).pvp_screen(b); note.text = s.t("pv.accepted", name=v["name"]) + "\n\n" + note.text
            return s.push(s.pvp_screen(b), (ch["user_id"], note))
        if what == "dc":
            c = P.decline(cid, int(a[0])); u = s.g.chars.get(c["from_id"])["user_id"]
            return s.push(s.pvp_hub(v), (u, Screen(s.t("pv.declined", name=v["name"]), [s.menu_btn()])))
        if what == "b":
            b = P.fresh(s.u["user_id"], int(a[0]))
            return s.pvp_screen(b) if b["status"] == "active" else s.pvp_hub(v)
        if what == "a": return s.pvp_act(v, *a)
        if what == "rk":
            pg = int(a[0]) if a else 0; rows_ = s.g.seasons.ranking(10, pg * 10)
            txt = s.t("pv.ranking") + "\n" + "\n".join(f"{pg*10+i+1}. {r['name']} — {r['rating']} ({r['wins']}W/{r['losses']}L)" for i, r in enumerate(rows_))
            nav = []
            if pg > 0: nav.append(Button("◀", f"pv:rk:{pg-1}"))
            if len(rows_) == 10: nav.append(Button("▶", f"pv:rk:{pg+1}"))
            return Screen(txt, ([nav] if nav else []) + [s.nav("pv:h", f"pv:rk:{pg}")])
        if what == "hs":
            h = P.history(cid, 8)
            lines = []
            for r in h:
                me_a = r["a_id"] == cid; opp = r["bn"] if me_a else r["an"]
                res = "🤝" if r["winner"] is None else ("🏆" if r["winner"] == cid else "💀")
                dl = (r["delta"] or {}).get("a" if me_a else "b", 0)
                lines.append(f"{res} {opp} · {r['kind']}" + (f" · {dl:+d}" if r["delta"] and r["delta"].get("rated") else ""))
            return Screen(s.t("pv.history") + "\n" + ("\n".join(lines) or "—"), [s.nav("pv:h", "pv:hs")])
        return Screen(None, alert=s.t("ui.unknown"))

    def pvp_hub(s, v):
        P = s.g.pvp; cid = v["id"]; se = s.g.seasons.current(); r = s.g.seasons.ensure(cid, se["id"])
        txt = s.t("pv.hub", rating=r["rating"], pos=s.g.seasons.position(cid), w=r["wins"], l=r["losses"], d=r["draws"],
                  left=fmt_time(se["end_ts"] - s.g.now()))
        pa = P.active(cid); n = len(P.inbox(cid))
        rows = []
        if pa: rows.append([Button("⚔️ " + s.t("pv.resume"), f"pv:b:{pa['id']}")])
        rows += [[Button("🎯 " + s.t("pv.challenge"), "pv:n"), Button("📨 " + s.t("pv.inbox") + (f" ({n})" if n else ""), "pv:in")],
                 [Button("🏆 " + s.t("pv.ranking"), "pv:rk:0"), Button("📜 " + s.t("pv.history"), "pv:hs")], s.nav("m", "pv:h")]
        return Screen(txt, rows)

    def do_challenge(s, name):
        v = s.char(); c = s.g.pvp.challenge(v["id"], name)
        note = Screen(s.t("pv.incoming", name=v["name"], level=v["level"], mins=s.g.content.social["pvp"]["challenge_expire_s"] // 60),
                      [[Button("✅ " + s.t("pv.accept"), f"pv:ac:{c['id']}"), Button("❌ " + s.t("pv.decline"), f"pv:dc:{c['id']}")]])
        return s.push(Screen(s.t("pv.sent", name=c["to_name"]), [[Button(ICON["back"] + " " + s.t("pv.title"), "pv:h")]]), (c["to_user"], note))

    def pvp_screen(s, b, events=None, alert=None):
        P = s.g.pvp; cid = s.g.chars.by_user(s.u["user_id"])["id"]
        st = P.state(b); me = P.me(b, cid); op = "b" if me == "a" else "a"
        u = st["units"][me]; o = st["units"][op]; pend = P.pending(b)
        txt = s.t("pv.battle", kind=s.t("pv.kind_" + b["kind"]), round=st["round"] + 1, you=u["name"], hp=bar(u["hp"], u["max_hp"]), hpn=f"{u['hp']}/{u['max_hp']}",
                  ch=bar(u["chakra"], u["max_chakra"]), chn=f"{u['chakra']}/{u['max_chakra']}", opp=o["name"], ohp=bar(o["hp"], o["max_hp"]),
                  ohpn=f"{o['hp']}/{o['max_hp']}")
        if events: txt += "\n\n" + s.render_events(st, events)
        left = max(0, b["deadline"] - s.g.now()); pre = f"pv:a:{b['id']}:{b['turn']}:"
        if me in pend:
            txt += "\n\n⏳ " + s.t("pv.waiting", secs=fmt_time(left))
            rows = [[Button(ICON["refresh"] + " " + s.t("ui.refresh"), f"pv:b:{b['id']}")]]
            return Screen(txt, rows, alert=alert)
        txt += "\n\n" + s.t("pv.your_turn", secs=fmt_time(left))
        usable = [k for k, sk in u["skills"].items() if u["cds"].get(k, 0) <= 0 and u["chakra"] >= sk["cost"]]
        has_j = any(k in s.c.jutsu for k in usable); has_s = any(k not in s.c.jutsu for k in usable)
        rows = [[Button("⚔️ " + s.t("bt.attack"), pre + "a"), Button("🛡 " + s.t("bt.defend"), pre + "d"), Button("💨 " + s.t("bt.dodge"), pre + "v2")],
                [Button("🌀 " + s.t("bt.jutsu"), pre + "j:0") if has_j else s.dis(s.t("bt.jutsu"), "no_usable_jutsu"),
                 Button("✨ " + s.t("bt.special"), pre + "sp:0") if has_s else s.dis(s.t("bt.special"), "no_special")],
                [Button("🏳 " + s.t("pv.forfeit"), pre + "fc"), Button(ICON["refresh"] + " " + s.t("ui.refresh"), f"pv:b:{b['id']}")]]
        return Screen(txt, rows, alert=alert)

    def pvp_act(s, v, bid, turn, what, arg=None, arg2=None):
        P = s.g.pvp; uid = s.u["user_id"]; pre = f"pv:a:{bid}:{turn}:"
        b = P.fresh(uid, int(bid))
        if b["status"] != "active": return s.pvp_hub(v)
        if b["turn"] != int(turn): return s.pvp_screen(b, alert=s.t("err.stale_button"))
        if what in ("j", "sp"):
            p = P.state(b)["units"][P.me(b, v["id"])]
            return s.skills_screen(p, pre, what == "sp", int(arg or 0), f"pv:b:{bid}")
        if what == "fc": return s.confirm(s.t("pv.forfeit_confirm"), pre + "f", f"pv:b:{bid}")
        action = {"a": {"type": "attack"}, "d": {"type": "defend"}, "v2": {"type": "dodge"}, "f": {"type": "flee"},
                  "s": {"type": "skill", "skill": arg}}.get(what)
        if not action: return Screen(None, alert=s.t("ui.unknown"))
        try: r = P.act(uid, int(bid), int(turn), action)
        except GameError as e:
            if e.code in ("battle_over", "stale_button", "already_acted"):
                b2 = P.for_user(uid, int(bid))
                return s.pvp_screen(b2, alert=s.err(e)) if b2["status"] == "active" else s.pvp_hub(v)
            return Screen(None, alert=s.err(e))
        return s.pvp_after(P.for_user(uid, int(bid)), r, notify=True)

    def pvp_after(s, b, r, notify=False):
        """Screen for this user after a round/battle update; optionally notifies the opponent."""
        P = s.g.pvp; mine = s.g.chars.by_user(s.u["user_id"])["id"]
        scr = s.pvp_result(b, r) if r.get("finished") else s.pvp_screen(b, r.get("events") or None)
        if not notify: return scr
        opp = b["b_id"] if mine == b["a_id"] else b["a_id"]
        if r.get("waiting"): return scr                       # opponent already has the current turn panel
        ou = s.g.chars.get(opp)["user_id"]
        return s.push(scr, (ou, s.other(ou).pvp_after(b, r)))

    def pvp_result(s, b, r):
        bb = s.g.db.one("SELECT * FROM pvp_battles WHERE id=?", (b["id"],)); st = json.loads(bb["state"])
        mine = s.g.chars.by_user(s.u["user_id"])["id"]; me_a = mine == bb["a_id"]
        key = "draw" if bb["winner"] is None else ("win" if bb["winner"] == mine else "lose")
        txt = s.t("pv.result_" + key, a=st["units"]["a"]["name"], b=st["units"]["b"]["name"])
        if r.get("forfeit"): txt += "\n" + s.t("pv.forfeited")
        d = r.get("delta")
        if d and d.get("rated"): txt += "\n" + s.t("pv.rating_change", n=f"{d['a' if me_a else 'b']:+d}")
        elif d is not None: txt += "\n" + s.t("pv.unrated")
        if bb["kind"] == "treason": txt += "\n\n" + s.t("pv.treason_" + ("win" if (bb["winner"] == bb["a_id"]) else "lose"))
        if r.get("events"): txt += "\n\n" + s.render_events(st, r["events"])
        return Screen(txt, [[Button("🥊 " + s.t("pv.title"), "pv:h")], s.menu_btn()])

    # ================================ village government ===============================================
    def r_gv(s, what="h", a=None, b=None, c=None):
        v = s.view(); cid = v["id"]; G = s.g.gov; cfg = G.cfg
        if what == "df" or what == "dg" or what == "dx":
            return s.defect_flow(v, what, a)
        if v["rogue"]: raise GameError("rogue_no_village")
        vid = v["village_id"]; G.tick(vid); role = G.role(v)
        if what == "h":
            st = G.state(vid); k = G.kage(vid); laws = G.laws(vid); el = G.election(vid)
            txt = s.t("gv.hub", village=s.vname(vid), kage=(k["name"] if k else s.n(s.c.villages[vid]["kage"]) + " (NPC)"), role=s.t("role." + role),
                      treasury=fmt(st["treasury"]), tax=int(G.tax_rate(vid) * 100), laws=", ".join(s.t("law." + l) for l in laws) or "—",
                      election=(s.t("gv.election_open", secs=fmt_time(el["end_ts"] - s.g.now())) if el else s.t("gv.election_none")),
                      term=(fmt_time(st["term_end"] - s.g.now()) if st["term_end"] else "—"))
            rows = [[Button("👥 " + s.t("gv.members"), "gv:mb:0"), Button("🗳 " + s.t("gv.election"), "gv:el")],
                    [Button("📜 " + s.t("gv.missions"), "gv:vm"), Button("💰 " + s.t("gv.donate"), "gv:dn")]]
            adm = []
            if G.can(v, "law"): adm.append(Button("⚖️ " + s.t("gv.laws"), "gv:lw"))
            if G.can(v, "announce"): adm.append(Button("📢 " + s.t("gv.announce"), "gv:an"))
            if adm: rows.append(adm)
            rows += [[Button("🚩 " + s.t("wr.title"), "wr:l"), Button("🗡 " + s.t("gv.treason"), "gv:tr")], s.nav("vl", "gv:h")]
            return Screen(txt, rows)
        if what == "mb":
            ms = G.members(vid); chunk, pg, pages = s.page(ms, int(a or 0))
            rows = [[Button(f"{s.t('role.' + m['role'])} · {m['name']} (Lv {m['level']})", f"gv:m:{m['id']}:{pg}")] for m in chunk]
            rows += s.pager("gv:mb", pg, pages); rows.append(s.nav("gv:h", f"gv:mb:{pg}"))
            return Screen(s.t("gv.members") + f" ({len(ms)})", rows)
        if what == "m":
            t = s.g.chars.get(int(a)); trole = G.role(t); pg = b or "0"
            txt = s.t("gv.member", name=t["name"], role=s.t("role." + trole), level=t["level"], strikes=t["strikes"], rating=s.g.pvp.rating(t["id"]))
            rows = []
            if t["id"] != cid and trole != "kage":
                ap = []
                if G.can(v, "appoint"): ap.append(Button("🎖 " + s.t("role.deputy"), f"gv:ap:{t['id']}:deputy"))
                if G.can(v, "appoint") or G.can(v, "appoint_commander"): ap.append(Button("🎖 " + s.t("role.commander"), f"gv:ap:{t['id']}:commander"))
                if ap: rows.append(ap)
                if trole in ("deputy", "commander"): rows.append([Button("⬇️ " + s.t("gv.demote"), f"gv:ap:{t['id']}:ninja")])
                if G.can(v, "strike") and G.rank(role) > G.rank(trole): rows.append([Button("⚠️ " + s.t("gv.strike"), f"gv:st:{t['id']}")])
                if G.can(v, "expel") and G.rank(role) > G.rank(trole): rows.append([Button("🚪 " + s.t("gv.expel"), f"gv:xc:{t['id']}")])
            rows.append(s.nav(f"gv:mb:{pg}", f"gv:m:{t['id']}:{pg}"))
            return Screen(txt, rows)
        if what == "ap":
            G.appoint(cid, int(a), b); o = s.r_gv("m", a); o.alert = s.t("gv.done"); return o
        if what == "st":
            r = G.strike(cid, int(a)); o = s.r_gv("mb", "0") if r["expelled"] else s.r_gv("m", a)
            o.alert = s.t("gv.striked", n=r["strikes"]); return o
        if what == "xc":
            return s.confirm(s.t("gv.confirm_expel", name=s.cname(int(a))), f"gv:ex:{a}", f"gv:m:{a}:0")
        if what == "ex":
            G.expel(cid, int(a)); o = s.r_gv("mb", "0"); o.alert = s.t("gv.expelled"); return o
        if what == "el":
            el = G.election(vid); rows = []
            if el:
                cands = G.candidates(el)
                txt = s.t("gv.election_text", secs=fmt_time(el["end_ts"] - s.g.now()), list="\n".join(f"{i+1}. {x['name']} (Lv {x['level']}) — {x['votes']} 🗳" for i, x in enumerate(cands)) or "—")
                for x in cands:
                    if x["id"] != cid: rows.append([Button("🗳 " + s.t("gv.vote_for", name=x["name"]), f"gv:vt:{x['id']}")])
            else: txt = s.t("gv.election_none_text")
            if not G.state(vid)["kage_id"]: rows.append([Button("👑 " + s.t("gv.run", fee=fmt(cfg["candidate_fee"])), "gv:rg")])
            rows.append(s.nav("gv:h", "gv:el"))
            return Screen(txt, rows)
        if what == "rg":
            G.register(cid); o = s.r_gv("el"); o.alert = s.t("gv.registered"); return o
        if what == "vt":
            G.vote(cid, int(a)); o = s.r_gv("el"); o.alert = s.t("gv.voted"); return o
        if what == "lw":
            on = set(G.laws(vid)); rows = [[Button(("✅ " if l["id"] in on else "⬜ ") + s.t("law." + l["id"]), f"gv:lt:{l['id']}:{0 if l['id'] in on else 1}")] for l in cfg["laws"]]
            rows.append(s.nav("gv:h", "gv:lw"))
            return Screen(s.t("gv.laws_text"), rows)
        if what == "lt":
            G.set_law(cid, a, b == "1"); return s.r_gv("lw")
        if what == "dn":
            if a:
                G.donate(cid, int(a)); o = s.r_gv("dn"); o.alert = s.t("gv.donated", n=fmt(int(a))); return o
            rows = [[Button(f"💰 {fmt(x)}", f"gv:dn:{x}") for x in (500, 2000, 10000)], s.nav("gv:h", "gv:dn")]
            return Screen(s.t("gv.donate_text", treasury=fmt(G.state(vid)["treasury"]), ryo=fmt(v["ryo"])), rows)
        if what == "vm":
            lst = G.vm_list(vid); act = G.vm_active(cid); rows = []
            for m in lst:
                rows.append([Button(f"📜 {s.n(G.mission_type(m['type_id'])['n'])} · {fmt(m['ryo'])}💰 · {m['taken']}/{m['slots']}", f"gv:va:{m['id']}")])
            txt = s.t("gv.vm_text")
            if act:
                left = act["ready_at"] - s.g.now()
                txt += "\n\n" + (s.t("gv.vm_ready") if left <= 0 else s.t("gv.vm_running", secs=fmt_time(left)))
                if left <= 0: rows.insert(0, [Button("🎁 " + s.t("ms.claim"), "gv:vc")])
            rows.append(s.nav("gv:h", "gv:vm"))
            return Screen(txt, rows)
        if what == "va":
            G.vm_accept(cid, int(a)); o = s.r_gv("vm"); o.alert = s.t("ms.started"); return o
        if what == "vc":
            res = G.vm_claim(cid); o = s.r_gv("vm"); o.alert = s.t("ms.claimed", ryo=fmt(res["ryo"]), xp=res["xp"]); return o
        if what == "an":
            if not G.can(v, "announce"): raise GameError("no_permission")
            if a is None:
                rows = [[Button(f"📢 {s.n(t['n'])} · Lv {t['level_req']}", f"gv:an:{t['id']}")] for t in cfg["mission_types"]]
                return Screen(s.t("gv.an_type"), rows + [s.nav("gv:h")])
            if b is None:
                rows = [[Button(f"💰 {fmt(x)}", f"gv:an:{a}:{x}") for x in (500, 1000, 2000, 5000)], s.nav("gv:an")]
                return Screen(s.t("gv.an_ryo"), rows)
            if c is None:
                rows = [[Button(f"👥 {x}", f"gv:an:{a}:{b}:{x}") for x in (1, 3, 5)], s.nav(f"gv:an:{a}")]
                return Screen(s.t("gv.an_slots", ryo=fmt(int(b))), rows)
            G.announce_mission(cid, a, int(b), int(c)); o = s.r_gv("vm"); o.alert = s.t("gv.announced"); return o
        if what == "tr":
            rows = [[Button("⚔️ " + s.t("gv.treason_duel"), "gv:tc")], [Button("📜 " + s.t("gv.treason_mission"), "ms:v:treason_archive")], s.nav("gv:h", "gv:tr")]
            return Screen(s.t("gv.treason_text", n=cfg["strike_limit"]), rows)
        if what == "tc": return s.confirm(s.t("gv.treason_confirm"), "gv:tb", "gv:tr")
        if what == "tb":
            b_ = G.treason_attack(cid); k = s.g.chars.get(b_["b_id"])
            note = s.other(k["user_id"]).pvp_screen(b_); note.text = s.t("pv.attacked", name=v["name"]) + "\n\n" + note.text
            return s.push(s.pvp_screen(b_), (k["user_id"], note))
        return Screen(None, alert=s.t("ui.unknown"))

    def defect_flow(s, v, what, vid):
        G = s.g.gov; c = G.cfg
        if not v["rogue"]: raise GameError("not_rogue")
        if what == "df":
            rows = [[Button("🏯 " + s.vname(x), f"gv:dg:{x}")] for x in s.c.villages]
            return Screen(s.t("gv.defect_text", ryo=fmt(c["defect_cost"]["ryo"]), item=s.iname_("pardon_writ", 1), h=c["defect_lock_h"]), rows + [s.nav("vl")])
        if what == "dg": return s.confirm(s.t("gv.defect_confirm", village=s.vname(vid)), f"gv:dx:{vid}", "gv:df")
        G.defect(v["id"], vid); o = s.menu(); o.alert = s.t("gv.defected", village=s.vname(vid)); return o

    # ================================ wars ===========================================================
    def war_label(s, w):
        att = s.vname(w["att_id"]) if w["att_type"] == "village" else "🏴 " + (s.g.bands.get(int(w["att_id"])) or {"name": "?"})["name"]
        return f"{att} → {s.vname(w['def_id'])}"

    def r_wr(s, what="l", a=None, b=None):
        v = s.view(); cid = v["id"]; W = s.g.wars; W.tick(); G = s.g.gov
        vid = None if v["rogue"] else v["village_id"]
        if what == "l":
            cur = W.current_village(vid) if vid else (W.current_band(v["band_id"]) if v["band_id"] else None)
            rows = []
            if cur: rows.append([Button("⚔️ " + s.war_label(cur), f"wr:v:{cur['id']}")])
            elif vid and G.can(v, "war"): rows.append([Button("🚩 " + s.t("wr.declare"), "wr:dl")])
            hist = [h for h in (W.history(vid, 5) if vid else []) if h["status"] == "ended"]
            lines = [f"{s.war_label(h)} — {s.t('wr.res_' + h['winner'])} ({h['att_score']}:{h['def_score']})" for h in hist]
            for h in hist[:3]: rows.append([Button("📜 " + s.war_label(h), f"wr:v:{h['id']}")])
            rows.append(s.nav("vl" if vid else "bd:h", "wr:l"))
            return Screen(s.t("wr.list", history="\n".join(lines) or "—"), rows)
        if what == "dl":
            rows = [[Button("🏯 " + s.vname(x), f"wr:dc:{x}")] for x in s.c.villages if x != vid and not W.current_village(x)]
            return Screen(s.t("wr.pick_target", cost=fmt(W.cfg["declare_cost"])), rows + [s.nav("wr:l")])
        if what == "dc": return s.confirm(s.t("wr.confirm_declare", village=s.vname(a), cost=fmt(W.cfg["declare_cost"])), f"wr:dg:{a}", "wr:dl")
        if what == "dg":
            w = W.declare_village(cid, a); return s.r_wr("v", str(w["id"]))
        if what == "j":
            side = W.join(cid, int(a)); o = s.r_wr("v", a); o.alert = s.t("wr.joined"); return o
        if what == "t":
            w = W.get(int(a)); rows = [[Button(f"🎯 {x['name']} (Lv {x['level']}) · {x['points']}", f"wr:at:{a}:{x['id']}")] for x in W.targets(int(a), cid)]
            return Screen(s.t("wr.pick_enemy"), rows + [s.nav(f"wr:v:{a}")])
        if what == "at":
            b_ = W.attack(cid, int(a), int(b)); k = s.g.chars.get(int(b))
            note = s.other(k["user_id"]).pvp_screen(b_); note.text = s.t("pv.attacked", name=v["name"]) + "\n\n" + note.text
            return s.push(s.pvp_screen(b_), (k["user_id"], note))
        w = W.get(int(a)); now = s.g.now()
        if not w: raise GameError("war_not_active")
        side = W.side(w, v); me = W.member(w["id"], cid)
        when = (s.t("wr.starts", secs=fmt_time(w["start_ts"] - now)) if w["status"] == "declared" else
                s.t("wr.ends", secs=fmt_time(w["end_ts"] - now)) if w["status"] == "active" else s.t("wr.res_" + (w["winner"] or "draw")))
        board = "\n".join(f"{i+1}. {x['name']} — {x['points']} ({x['fights']})" for i, x in enumerate(W.scoreboard(w["id"]))) or "—"
        n_att = s.g.db.one("SELECT COUNT(*) c FROM war_members WHERE war_id=? AND side='att'", (w["id"],))["c"]
        n_def = s.g.db.one("SELECT COUNT(*) c FROM war_members WHERE war_id=? AND side='def'", (w["id"],))["c"]
        txt = s.t("wr.detail", label=s.war_label(w), when=when, a=w["att_score"], d=w["def_score"], na=n_att, nd=n_def, board=board,
                  fights=(f"{me['fights']}/{W.cfg['max_fights']}" if me else "—"))
        rows = []
        if w["status"] in ("declared", "active") and side and not me: rows.append([Button("➕ " + s.t("wr.join"), f"wr:j:{w['id']}")])
        if w["status"] == "active" and me:
            rows.append([Button("⚔️ " + s.t("wr.attack"), f"wr:t:{w['id']}")] if not s.g.pvp.busy(cid) else [s.dis(s.t("wr.attack"), "already_in_battle")])
        rows.append(s.nav("wr:l" if vid else "bd:h", f"wr:v:{w['id']}"))
        return Screen(txt, rows)

    # ================================ outlaw bands ====================================================
    def r_bd(s, what="h", a=None, b=None):
        v = s.view(); cid = v["id"]; Bd = s.g.bands; cfg = Bd.cfg; band = Bd.of(cid)
        if what == "h":
            rk = "\n".join(f"{i+1}. {x['name']} — {x['points']}" for i, x in enumerate(Bd.ranking(3))) or "—"
            if not v["rogue"]: return Screen(s.t("bd.not_rogue", rank=rk, slots=f"{Bd.active_count()}/{cfg['max_bands']}"), [s.nav("m", "bd:h")])
            if not band:
                inv = Bd.invites(cid)
                rows = [[Button("➕ " + s.t("bd.create"), "bd:cr")]] + [[Button(f"📨 {i['name']}", f"bd:ia:{i['band_id']}")] for i in inv]
                rows.append(s.nav("m", "bd:h"))
                cr = cfg["create"]
                return Screen(s.t("bd.none", rank=rk, slots=f"{Bd.active_count()}/{cfg['max_bands']}", req=s.req_lines(cid, cr)), rows)
            ms = Bd.members(band["id"]); war = s.g.wars.current_band(band["id"]); lead = band["leader_id"] == cid
            txt = s.t("bd.hub", name=band["name"], leader=s.cname(band["leader_id"]), n=len(ms), max=cfg["max_members"], treasury=fmt(band["treasury"]),
                      points=band["points"], members=", ".join(f"{m['name']} (Lv {m['level']})" for m in ms), war=(s.war_label(war) if war else "—"))
            rows = [[Button("📜 " + s.t("m.missions"), "ms:l"), Button("💰 " + s.t("bd.donate"), "bd:dn")]]
            if war: rows.append([Button("⚔️ " + s.t("wr.title"), f"wr:v:{war['id']}")] + ([Button("💎 " + s.t("bd.heist"), f"bd:hx:{war['def_id']}")] if lead else []))
            if lead:
                if not war: rows.append([Button("🔥 " + s.t("bd.raid"), "bd:wd")])
                rows.append([Button("✉️ " + s.t("bd.invite"), "bd:in"), Button("👢 " + s.t("bd.kick"), "bd:kk")])
                rows.append([Button("💥 " + s.t("bd.disband"), "bd:dc")])
            else: rows.append([Button("🚪 " + s.t("bd.leave"), "bd:lc")])
            rows.append(s.nav("m", "bd:h"))
            return Screen(txt, rows)
        if what == "cr":
            Bd.cfg; s.g.chars.require_active(s.u["user_id"])
            if not v["rogue"]: raise GameError("not_rogue")
            s.g.players.set_state(s.u["user_id"], "await_band")
            return Screen(s.t("bd.ask_name"), [[Button(ICON["back"] + " " + s.t("ui.cancel"), "bd:h")]])
        if what == "in":
            s.g.players.set_state(s.u["user_id"], "await_binvite")
            return Screen(s.t("bd.ask_invite"), [[Button(ICON["back"] + " " + s.t("ui.cancel"), "bd:h")]])
        if what == "ia":
            Bd.accept(cid, int(a)); o = s.r_bd("h"); o.alert = s.t("bd.joined"); return o
        if what == "dn":
            if a:
                Bd.donate(cid, int(a)); o = s.r_bd("h"); o.alert = s.t("gv.donated", n=fmt(int(a))); return o
            return Screen(s.t("bd.donate_text"), [[Button(f"💰 {fmt(x)}", f"bd:dn:{x}") for x in (500, 2000, 10000)], s.nav("bd:h")])
        if what == "kk":
            rows = [[Button(f"👢 {m['name']}", f"bd:k:{m['id']}")] for m in Bd.members(band["id"]) if m["id"] != cid]
            return Screen(s.t("bd.kick"), rows + [s.nav("bd:h")])
        if what == "k":
            Bd.kick(cid, int(a)); o = s.r_bd("h"); o.alert = s.t("gv.done"); return o
        if what == "lc": return s.confirm(s.t("bd.confirm_leave"), "bd:l", "bd:h")
        if what == "l":
            Bd.leave(cid); o = s.r_bd("h"); o.alert = s.t("gv.done"); return o
        if what == "dc": return s.confirm(s.t("bd.confirm_disband"), "bd:d", "bd:h")
        if what == "d":
            Bd.disband(cid); o = s.r_bd("h"); o.alert = s.t("gv.done"); return o
        if what == "wd":
            rows = [[Button("🏯 " + s.vname(x), f"bd:wc:{x}")] for x in s.c.villages if not s.g.wars.current_village(x)]
            return Screen(s.t("wr.pick_target", cost=fmt(s.g.wars.cfg["band_declare_cost"])), rows + [s.nav("bd:h")])
        if what == "wc": return s.confirm(s.t("wr.confirm_declare", village=s.vname(a), cost=fmt(s.g.wars.cfg["band_declare_cost"])), f"bd:wg:{a}", "bd:wd")
        if what == "wg":
            w = s.g.wars.declare_band(cid, a); return s.r_wr("v", str(w["id"]))
        if what == "hx":
            r = Bd.heist(cid, a); o = s.r_bd("h")
            o.alert = s.t("bd.heist_ok", n=fmt(r["loot"])) if r["success"] else s.t("bd.heist_fail", n=fmt(r["penalty"])); return o
        return Screen(None, alert=s.t("ui.unknown"))

    def do_band_create(s, name):
        b = s.g.bands.create(s.char()["id"], name)
        o = s.r_bd("h"); o.alert = s.t("bd.created", name=b["name"]); return o

    def do_band_invite(s, name):
        v = s.char(); t = s.g.bands.invite(v["id"], name)
        note = Screen(s.t("bd.invited", band=s.g.bands.of(v["id"])["name"]), [[Button("📨 " + s.t("bd.open"), "bd:h")]])
        return s.push(Screen(s.t("bd.invite_sent", name=t["name"]), [[Button(ICON["back"] + " " + s.t("m.band"), "bd:h")]]), (t["user_id"], note))
