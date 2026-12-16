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
        self.settings = L("settings.json")
        self.races = {x["id"]: x for x in L("races.json")}
        self.villages = {x["id"]: x for x in L("villages.json")}
        self.jutsu = {x["id"]: x for x in L("jutsu.json")}
        self.items = {x["id"]: x for x in L("items.json")}
        self.enemies = {x["id"]: x for x in L("enemies.json")}
        self.missions = {x["id"]: x for x in L("missions.json")}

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
        return p
