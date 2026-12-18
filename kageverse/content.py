import json
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"

def loc(obj, lang, default="fa"):
    if isinstance(obj, dict):
        return obj.get(lang) or obj.get(default) or next(iter(obj.values()), "")
    return str(obj)

class Content:
    """All game data lives in JSON files: adding a race/jutsu/boss/item needs no code changes."""
    def __init__(self, data_dir=None):
        d = Path(data_dir) if data_dir else DATA_DIR
        L = lambda n: json.loads((d / n).read_text(encoding="utf-8"))
        O = lambda n, default: L(n) if (d / n).exists() else default
        self.settings = L("settings.json")
        self.langs = self.settings["languages"]
        self.races = {x["id"]: x for x in L("races.json")}
        self.villages = {x["id"]: x for x in L("villages.json")}
        self.jutsu = {x["id"]: x for x in L("jutsu.json")}
        self.items = {x["id"]: x for x in L("items.json")}
        self.enemies = {x["id"]: x for x in L("enemies.json")}
        self.missions = {x["id"]: x for x in L("missions.json")}
        # ---- phase 2 / 3 / 4 extension files (all optional) ------------------------------------
        self.races.update({x["id"]: x for x in O("races_p4.json", [])})       # overrides the disabled phase-1 placeholder
        self.jutsu.update({x["id"]: x for x in O("jutsu_p2.json", [])})
        self.items.update({x["id"]: x for x in O("items_p2.json", [])})
        self.items.update({x["id"]: x for x in O("items_p4.json", [])})
        self.missions.update({x["id"]: x for x in O("missions_p2.json", [])})
        self.missions.update({x["id"]: x for x in O("missions_p4.json", [])})
        self.abilities = O("abilities.json", {})
        self.abilities.update(O("abilities_p4.json", {}))
        self.eyes = O("eyes.json", {"race": None, "stages": [], "patterns": {}})
        bj = O("beasts.json", {"cfg": {}, "list": []})
        self.beast_cfg = bj["cfg"]
        self.beasts = {x["id"]: x for x in bj["list"]}
        lg = O("legends.json", {"cfg": {}, "list": []})
        self.legend_cfg = lg["cfg"]
        self.legends = {x["id"]: x for x in lg["list"]}
        self.social = O("social.json", {})
        self.endgame = O("endgame.json", {})
        self._build_beasts()
        self.worldbosses = self._build_worldbosses()
        self._apply_endgame()

    # ---- derived content ---------------------------------------------------------------------
    def _build_beasts(self):
        """Beast cores (items) and beast-power skills are generated from compact data."""
        cfg = self.beast_cfg
        for b in self.beasts.values():
            self.items["core_" + b["id"]] = {
                "id": "core_" + b["id"], "type": "rare", "rarity": "legendary", "value": 12000, "shop": None,
                "slot": None, "stats": {}, "min_level": 1, "effect": {},
                "n": {l: ("هسته " if l == "fa" else "") + b["n"][l] + ("" if l == "fa" else " Core") for l in self.langs}}
            t = b["tier"]
            for k, tpl in enumerate(cfg.get("skills", [])):
                power = int(tpl.get("power", cfg["power_base"] * tpl.get("power_mult", 0) * (1 + cfg["power_growth"] * (t - 1))))
                eff = tpl.get("effect") or (dict(cfg["element_effects"][b["element"]]) if tpl.get("effect_by_element") else None)
                self.abilities["bs_%s_%d" % (b["id"], k)] = {
                    "n": {l: tpl["n"][l].replace("{name}", b["n"][l]) for l in self.langs},
                    "d": tpl["d"], "power": power, "cost": tpl["cost"], "cd": tpl["cd"],
                    "element": b["element"] if power > 0 else None, "effect": eff, "school": "beast",
                    "pierce": tpl.get("pierce", 0.0), "hp_cost": tpl.get("hp_cost", 0.0), "drain": tpl.get("drain", 0.0)}
        # special-power schools (resistance hooks): eye abilities are tagged here, ripple ones in their data
        for s in self.eyes.get("stages", []):
            for a in s.get("abilities", []): self.abilities[a].setdefault("school", "eye")
        for pt in self.eyes.get("patterns", {}).values():
            for a in pt["abilities"]: self.abilities[a].setdefault("school", "eye")

    def _build_worldbosses(self):
        wb = {}
        cfg = self.beast_cfg
        for b in self.beasts.values():
            t = b["tier"]; sc = cfg["scale"]
            g = lambda k: int(sc[k][0] * sc[k][1] ** (t - 1))
            elname = cfg["elnames"][b["element"]]
            skills = {}
            for s in cfg["boss_skills"]:
                power = int(s.get("power", cfg["power_base"] * s.get("power_mult", 0) * (1 + cfg["power_growth"] * (t - 1))))
                eff = s.get("effect") or (dict(cfg["element_effects"][b["element"]]) if s.get("effect_by_element") else None)
                skills[s["id"]] = {"n": {l: s["n"][l].replace("{el}", elname[l]) for l in self.langs},
                                   "power": power, "cost": s["cost"], "cd": s["cd"],
                                   "element": b["element"] if s.get("element") else None, "effect": eff}
            wb[b["id"]] = {
                "id": b["id"], "kind": "beast", "n": b["n"], "element": b["element"], "tier": t,
                "d": {l: ("ابرحیوان عنصر " + elname["fa"]) if l == "fa" else ("Great Beast of " + elname["en"]) for l in self.langs},
                "location": b["loc"], "level_req": int(sc["level_req"][0] + sc["level_req"][1] * (t - 1)),
                "stats": {k: g(k) for k in ("hp", "chakra", "atk", "def", "spd")}, "skills": skills, "ai": list(cfg["boss_ai"]),
                "enrage": cfg.get("enrage"), "reward": {"xp": g("xp"), "ryo": [g("ryo_lo"), g("ryo_hi")]},
                "drops": list(cfg["boss_drops"]) + [{"item": "core_" + b["id"], "chance": cfg.get("core_chance", 0.35), "min": 1, "max": 1}],
                "rules": {**cfg["rules"], **b.get("rules", {})}}
        for e in self.legends.values():
            wb[e["id"]] = {**e, "kind": "legend", "rules": {**self.legend_cfg["rules"], **e.get("rules", {})}}
        return wb

    def _apply_endgame(self):
        """Phase 4: gear passives, extra (rare) drops and the tenfold colossus world boss."""
        eg = self.endgame
        if not eg: return
        for iid, p in eg.get("passives", {}).items():
            if iid in self.items: self.items[iid]["passive"] = p
        for bid, drops in eg.get("extra_drops", {}).items():
            if bid in self.worldbosses: self.worldbosses[bid]["drops"] = list(self.worldbosses[bid]["drops"]) + drops
        boss = eg.get("boss")
        if boss:
            self.worldbosses[boss["id"]] = {**boss, "kind": "tenfold", "rules": {**eg["tenfold"]["rules"], **boss.get("rules", {})}}

    def validate(self):
        """Returns a list of data problems (empty = consistent)."""
        p = []
        def chk_loc(o, where):
            if not isinstance(o, dict) or not all(o.get(l) for l in self.settings["languages"]):
                p.append(f"missing localized text: {where}")
        el = set(self.settings["start"]["element_order"])
        for r in self.races.values():
            chk_loc(r["n"], "race " + r["id"]); chk_loc(r["d"], "race desc " + r["id"])
            if r["affinity"] and r["affinity"] not in el: p.append("bad affinity " + r["id"])
            for b in r["banned"]:
                if b not in el: p.append("bad banned element " + r["id"])
        for v in self.villages.values(): chk_loc(v["n"], "village " + v["id"]); chk_loc(v["kage"], "kage")
        for j in self.jutsu.values():
            chk_loc(j["n"], "jutsu " + j["id"]); chk_loc(j["d"], "jutsu desc " + j["id"])
            if j["element"] not in el: p.append("bad element " + j["id"])
            sc = j["learn"].get("scroll")
            if sc and (sc not in self.items or self.items[sc]["effect"].get("learn_jutsu") != j["id"]):
                p.append("scroll mismatch " + j["id"])
        for i in self.items.values():
            chk_loc(i["n"], "item " + i["id"])
            lj = i["effect"].get("learn_jutsu")
            if lj and lj not in self.jutsu: p.append("scroll jutsu missing " + i["id"])
        for e in self.enemies.values():
            chk_loc(e["n"], "enemy " + e["id"])
            for d in e["drops"]:
                if d["item"] not in self.items: p.append(f"drop {d['item']} in {e['id']}")
            for s in e["ai"]:
                if s not in e["skills"]: p.append(f"ai skill {s} in {e['id']}")
        for m in self.missions.values():
            chk_loc(m["n"], "mission " + m["id"])
            for it in m["reward"]["items"]:
                if it not in self.items: p.append(f"mission item {it}")
            for j in m["reward"]["jutsu"]:
                if j not in self.jutsu: p.append(f"mission jutsu {j}")
            if m["village"] and m["village"] not in self.villages: p.append("mission village " + m["id"])
        for lv in self.settings["upgrade"]["levels"]:
            for it in lv["mats"]:
                if it not in self.items: p.append("upgrade mat " + it)
        # ---- phase 2 / 3 -------------------------------------------------------------------
        for aid, a in self.abilities.items():
            chk_loc(a["n"], "ability " + aid); chk_loc(a["d"], "ability desc " + aid)
            if a.get("element") and a["element"] not in el: p.append("ability element " + aid)
        def chk_req(req, where):
            for it in req.get("items", {}):
                if it not in self.items and it != "core": p.append(f"{where}: item {it}")
            for j in req.get("jutsu", []):
                if j not in self.jutsu: p.append(f"{where}: jutsu {j}")
            for m in req.get("missions", []):
                if m not in self.missions: p.append(f"{where}: mission {m}")
            if req.get("race") and req["race"] not in self.races: p.append(f"{where}: race {req['race']}")
        for s in self.eyes["stages"]:
            chk_loc(s["n"], "eye stage " + s["id"]); chk_loc(s["d"], "eye stage desc " + s["id"]); chk_req(s["req"], "eye " + s["id"])
            for a in s.get("abilities", []):
                if a not in self.abilities: p.append(f"eye ability {a}")
        for pid, pt in self.eyes["patterns"].items():
            chk_loc(pt["n"], "pattern " + pid); chk_loc(pt["d"], "pattern desc " + pid); chk_req(pt["req"], "pattern " + pid)
            for a in pt["abilities"]:
                if a not in self.abilities: p.append(f"pattern ability {a}")
        for st in self.beast_cfg.get("stages", []):
            chk_loc(st["n"], "beast stage " + st["id"]); chk_req(st.get("req", {}), "beast stage " + st["id"])
        for b in self.beasts.values():
            chk_loc(b["n"], "beast " + b["id"]); chk_loc(b["loc"], "beast loc " + b["id"])
            if b["element"] not in el: p.append("beast element " + b["id"])
        for w in self.worldbosses.values():
            chk_loc(w["n"], "boss " + w["id"])
            for d in w["drops"]:
                if d["item"] not in self.items: p.append(f"drop {d['item']} in {w['id']}")
            for s in w["ai"]:
                if s not in w["skills"]: p.append(f"ai skill {s} in {w['id']}")
        for a in set(self.social.get("pvp", {}).get("tier_items", [])):
            if a not in self.items: p.append("pvp tier item " + a)
        # ---- phase 4 ---------------------------------------------------------------------------
        eg = self.endgame
        if eg:
            if eg["race"] not in self.races or not self.races[eg["race"]]["enabled"]: p.append("endgame race missing/disabled")
            if eg["fruit"]["item"] not in self.items: p.append("fruit item")
            for key in ("ripple", "rinne"):
                chk_req(eg[key]["req"], "endgame " + key)
                for a in eg[key]["abilities"]:
                    if a not in self.abilities: p.append(f"{key} ability {a}")
            for st in eg["tenfold"]["stages"]:
                chk_loc(st["n"], "tenfold stage " + st["id"]); chk_req(st.get("req", {}), "tenfold " + st["id"])
                for a in st["skills"]:
                    if a not in self.abilities: p.append(f"tenfold ability {a}")
            for iid in eg.get("passives", {}):
                if iid not in self.items: p.append("passive item " + iid)
            for r in eg.get("recipes", []):
                chk_loc(r["n"], "recipe " + r["id"]); chk_req(r["req"], "recipe " + r["id"])
                for it in r["out"]:
                    if it not in self.items: p.append(f"recipe output {it}")
            for bid in eg.get("extra_drops", {}):
                if bid not in self.worldbosses: p.append("extra drop boss " + bid)
            for k in ("tenfold_item",):
                if eg["tenfold"]["seal"]["item"] not in self.items: p.append("tenfold seal item")
            counters = eg["balance"]["pvp"]["counters"]
            if set(counters) != set(counters.values()): p.append("counter matrix must be a cycle over the same tags")
        return p
