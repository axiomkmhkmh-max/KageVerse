"""Pure turn-based combat engine. No DB, no Telegram. State is a JSON-serializable dict,
supports N units / teams, so PvP, group bosses and wars reuse it.

Phase 2/3 additions (all optional, data driven):
  skill fields : pierce (ignore fraction of defense), drain (heal fraction of damage), hp_cost (self damage, never lethal)
  effects      : silence, counter (reflect), haste, phase (extra dodge), cleanse (remove debuffs + heal)
  state flags  : state["pvp"] -> round limit is a draw; cfg["skill_power_cap"] caps skill power (PvP balance)
Phase 4 additions (balance layer):
  skill field  : school ("ripple", ...) -> reduced by unit["school_resist"][school]
  effect       : absorb (damage taken refunds chakra)
  unit fields  : build + vs (counter-build multipliers), element/school resist may be negative (= weakness)
  state["used"]: {unit_id: {skill_id: times}} so services can charge daily ability limits"""

NEG = ("weaken", "slow", "burn", "stun", "silence")

class CombatError(Exception):
    def __init__(self, code, **p):
        super().__init__(code); self.code = code; self.params = p

def make_unit(uid, name, team, stats, skills=None, *, human=False, ai=None, affinity=(), elem_bonus=None,
              crit=0.05, dodge_bonus=0.0, resist=None, enrage=None, hp=None, chakra=None,
              school_resist=None, build=None, vs=None):
    return {"id": uid, "name": name, "team": team, "human": human,
            "max_hp": int(stats["hp"]), "hp": int(stats["hp"] if hp is None else hp),
            "max_chakra": int(stats["chakra"]), "chakra": int(stats["chakra"] if chakra is None else chakra),
            "atk": float(stats["atk"]), "def": float(stats["def"]), "spd": float(stats["spd"]),
            "crit": crit, "dodge_bonus": dodge_bonus, "affinity": list(affinity), "elem_bonus": elem_bonus or {},
            "resist": resist or {}, "school_resist": school_resist or {}, "build": build, "vs": vs or {},
            "skills": skills or {}, "cds": {}, "status": [], "guard": False,
            "evading": False, "stun_immune": 0, "ai": ai or [], "enrage": enrage, "enraged": False}

def new_state(units, cfg, player_id, player_team=0):
    return {"round": 0, "status": "active", "player_id": player_id, "player_team": player_team,
            "units": {u["id"]: u for u in units}, "cfg": cfg}

def eff(u, stat):
    v = u[stat]
    for s in u["status"]:
        if s["type"] == "weaken" and stat == "atk": v *= 1 - s["value"]
        elif s["type"] == "slow" and stat == "spd": v *= 1 - s["value"]
        elif s["type"] == "haste" and stat == "spd": v *= 1 + s["value"]
    return v

def _clamp(x, lo, hi): return max(lo, min(hi, x))
def _enemies(state, u): return [x for x in state["units"].values() if x["team"] != u["team"] and x["hp"] > 0]

def dodge_chance(att, tgt):
    d = eff(tgt, "spd") - eff(att, "spd")
    base = _clamp(0.40 + d * 0.01, 0.15, 0.80) if tgt["evading"] else _clamp(0.03 + d * 0.003, 0.0, 0.25)
    phase = sum(s["value"] for s in tgt["status"] if s["type"] == "phase")
    return _clamp(base + tgt["dodge_bonus"] + phase, 0.0, 0.85)

def _hit(state, att, tgt, raw, rng, ev, skill=None, element=None, pierce=0.0, school=None):
    if rng.random() < dodge_chance(att, tgt):
        ev.append({"k": "dodge", "a": att["id"], "t": tgt["id"], "s": skill}); return 0
    crit = rng.random() < att["crit"]
    cfg = state["cfg"]
    dmg = raw * (cfg["crit_mult"] if crit else 1.0)
    dmg = dmg * 100.0 / (100.0 + eff(tgt, "def") * (1.0 - pierce))   # diminishing returns on defense
    if tgt["guard"]: dmg *= cfg["guard_mult"]
    for s in tgt["status"]:
        if s["type"] == "shield": dmg *= 1 - s["value"]
    if element: dmg *= 1 - tgt["resist"].get(element, 0.0)            # negative resist = weakness
    if school: dmg *= 1 - tgt.get("school_resist", {}).get(school, 0.0)  # resistance to special-power schools
    vs = att.get("vs")
    if vs: dmg *= vs.get(tgt.get("build"), 1.0)                          # counter-build bonus
    dmg = max(1, int(round(dmg)))
    tgt["hp"] = max(0, tgt["hp"] - dmg)
    ev.append({"k": "hit", "a": att["id"], "t": tgt["id"], "dmg": dmg, "crit": crit, "s": skill})
    if tgt["hp"] == 0:
        ev.append({"k": "down", "t": tgt["id"]})
    else:
        for s in tgt["status"]:
            if s["type"] == "absorb":
                gain = min(tgt["max_chakra"] - tgt["chakra"], int(dmg * s["value"]))
                if gain > 0:
                    tgt["chakra"] += gain; ev.append({"k": "absorb", "t": tgt["id"], "chakra": gain})
                break
        if att is not tgt and att["hp"] > 0:
            for s in tgt["status"]:
                if s["type"] == "counter":
                    back = max(1, int(dmg * s["value"]))
                    att["hp"] = max(0, att["hp"] - back)
                    ev.append({"k": "reflect", "a": tgt["id"], "t": att["id"], "dmg": back})
                    if att["hp"] == 0: ev.append({"k": "down", "t": att["id"]})
                    break
    return dmg

def _apply(src, tgt, e, rng, ev):
    if rng.random() >= e.get("chance", 1.0): return
    t = e["type"]
    if t in ("stun", "silence") and tgt["stun_immune"] > 0: return   # anti control-lock
    if t == "cleanse":
        tgt["status"] = [s for s in tgt["status"] if s["type"] not in NEG]
        heal = min(tgt["max_hp"] - tgt["hp"], int(tgt["max_hp"] * e.get("value", 0)))
        tgt["hp"] += heal
        ev.append({"k": "cleanse", "t": tgt["id"], "hp": heal}); return
    st = {"type": t, "turns": max(1, e.get("turns", 1)), "value": e.get("value", 0)}
    if t == "burn": st["dmg"] = max(1, int(e["value"] * src["atk"]))
    old = next((s for s in tgt["status"] if s["type"] == t), None)
    if old:
        for k in st:
            if k != "type": old[k] = max(old[k], st[k])
    else: tgt["status"].append(st)
    ev.append({"k": "status", "t": tgt["id"], "type": t, "turns": st["turns"]})

def _silenced(u): return any(s["type"] == "silence" for s in u["status"])

def validate(state, uid, action):
    u = state["units"][uid]; t = action.get("type")
    if t not in ("attack", "defend", "dodge", "skill", "item"): raise CombatError("bad_action")
    if t == "skill":
        sk = u["skills"].get(action.get("skill"))
        if not sk: raise CombatError("unknown_skill")
        if _silenced(u): raise CombatError("silenced")
        if u["cds"].get(action["skill"], 0) > 0: raise CombatError("skill_cooldown", turns=u["cds"][action["skill"]])
        if u["chakra"] < sk["cost"]: raise CombatError("no_chakra", need=sk["cost"])

def _ai(u):
    if _silenced(u): return {"type": "attack"}
    for sid in u["ai"]:
        sk = u["skills"][sid]
        if u["cds"].get(sid, 0) <= 0 and u["chakra"] >= sk["cost"]: return {"type": "skill", "skill": sid}
    return {"type": "attack"}

def _act(state, u, a, rng, ev):
    stun = next((s for s in u["status"] if s["type"] == "stun"), None)
    if stun:
        u["status"].remove(stun); u["stun_immune"] = 2
        ev.append({"k": "stunned", "a": u["id"]}); return
    u["guard"] = False; u["evading"] = False
    en = u["enrage"]
    if en and not u["enraged"] and u["hp"] <= u["max_hp"] * en["hp_pct"]:
        u["enraged"] = True; u["atk"] *= en["atk_mult"]; ev.append({"k": "enrage", "a": u["id"]})
    foes = _enemies(state, u)
    if not foes: return
    tgt = state["units"].get(a.get("target")) if a.get("target") in state["units"] else foes[0]
    if tgt["hp"] <= 0 or tgt["team"] == u["team"]: tgt = foes[0]
    t = a["type"]
    if t == "skill" and _silenced(u): t = "attack"          # silenced units fall back to a basic attack
    cfg = state["cfg"]
    if t == "defend":
        u["guard"] = True
        u["chakra"] = min(u["max_chakra"], u["chakra"] + int(u["max_chakra"] * 0.05) + 1)
        ev.append({"k": "guard", "a": u["id"]})
    elif t == "dodge":
        u["evading"] = True; ev.append({"k": "evade", "a": u["id"]})
    elif t == "item":
        dh = min(u["max_hp"] - u["hp"], a.get("hp", 0)); dc = min(u["max_chakra"] - u["chakra"], a.get("chakra", 0))
        u["hp"] += dh; u["chakra"] += dc
        ev.append({"k": "item", "a": u["id"], "hp": dh, "chakra": dc})
    elif t == "attack":
        _hit(state, u, tgt, eff(u, "atk") * rng.uniform(0.9, 1.1), rng, ev)
    elif t == "skill":
        sid = a["skill"]; sk = u["skills"][sid]
        u["chakra"] -= sk["cost"]
        if sk["cd"] > 0: u["cds"][sid] = sk["cd"] + 1
        used = state.setdefault("used", {}).setdefault(u["id"], {}); used[sid] = used.get(sid, 0) + 1
        hc = sk.get("hp_cost", 0) or 0
        if hc:
            loss = min(u["hp"] - 1, int(u["max_hp"] * hc))
            if loss > 0:
                u["hp"] -= loss; ev.append({"k": "cost", "a": u["id"], "dmg": loss})
        landed = True
        power = sk["power"]; cap = cfg.get("skill_power_cap")
        if cap and power > cap: power = cap
        if power > 0:
            el = sk.get("element"); mult = 1.0
            if el and el in u["affinity"]: mult *= cfg["affinity_mult"]
            if el: mult *= 1 + u["elem_bonus"].get(el, 0)
            raw = (eff(u, "atk") * 0.4 + power) * mult * rng.uniform(0.9, 1.1)
            dealt = _hit(state, u, tgt, raw, rng, ev, skill=sid, element=el, pierce=sk.get("pierce", 0.0) or 0.0, school=sk.get("school"))
            landed = dealt > 0
            dr = sk.get("drain", 0) or 0
            if dealt and dr and u["hp"] > 0:
                heal = min(u["max_hp"] - u["hp"], int(dealt * dr))
                if heal > 0:
                    u["hp"] += heal; ev.append({"k": "drain", "a": u["id"], "hp": heal})
        else:
            ev.append({"k": "cast", "a": u["id"], "s": sid})
        e = sk.get("effect")
        if e and u["hp"] > 0:
            if e.get("target") == "self": _apply(u, u, e, rng, ev)
            elif landed and tgt["hp"] > 0: _apply(u, tgt, e, rng, ev)

def _end_round(state, ev, cfg):
    for u in state["units"].values():
        if u["hp"] <= 0: continue
        for s in u["status"]:
            if s["type"] == "burn":
                u["hp"] = max(0, u["hp"] - s["dmg"]); ev.append({"k": "burn", "t": u["id"], "dmg": s["dmg"]})
                if u["hp"] == 0: ev.append({"k": "down", "t": u["id"]})
        if u["hp"] <= 0: continue
        for s in u["status"]:
            if s["type"] != "stun": s["turns"] -= 1
        u["status"] = [s for s in u["status"] if s["type"] == "stun" or s["turns"] > 0]
        for k in list(u["cds"]):
            u["cds"][k] -= 1
            if u["cds"][k] <= 0: del u["cds"][k]
        u["stun_immune"] = max(0, u["stun_immune"] - 1)
        u["chakra"] = min(u["max_chakra"], u["chakra"] + int(u["max_chakra"] * cfg["chakra_regen_pct"]) + 1)

def _check(state):
    teams = {u["team"] for u in state["units"].values() if u["hp"] > 0}
    if state["player_team"] in teams and len(teams) == 1: state["status"] = "won"
    elif state["player_team"] not in teams or len(teams) == 1: state["status"] = "lost"
    elif state["round"] >= state["cfg"]["max_rounds"]: state["status"] = "draw" if state.get("pvp") else "lost"

def step(state, actions, rng):
    """Plays one full round. `actions` maps unit id -> action for human units; others use AI."""
    if state["status"] != "active": raise CombatError("battle_over")
    state["round"] += 1
    ev = []
    order = sorted((u for u in state["units"].values() if u["hp"] > 0), key=lambda u: (-eff(u, "spd"), u["team"], u["id"]))
    for u in order:
        if u["hp"] <= 0: continue
        _check(state)
        if state["status"] != "active": break
        a = actions.get(u["id"]) or ({"type": "defend"} if u["human"] else _ai(u))
        _act(state, u, a, rng, ev)
    if state["status"] == "active":
        _check(state)
    if state["status"] == "active":
        _end_round(state, ev, state["cfg"]); _check(state)
    return ev
