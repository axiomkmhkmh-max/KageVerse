"""Dynamic PNG cards (Pillow). Cards are drawn in Latin script by design (names use the English
data field) so rendering never depends on Persian shaping; localized text goes in the caption."""
import io
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont
from .design import PALETTE as P, RARITY_COLORS

W, H = 800, 450
_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf"]
_FONTS_R = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"]

@lru_cache(maxsize=32)
def _font(size, bold=True):
    for p in (_FONTS if bold else _FONTS_R):
        try: return ImageFont.truetype(p, size)
        except OSError: continue
    return ImageFont.load_default()

def _base(accent):
    img = Image.new("RGB", (W, H), P["bg_top"]); d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(P["bg_top"][i] * (1 - t) + P["bg_bottom"][i] * t) for i in range(3)))
    d.rounded_rectangle([14, 14, W - 14, H - 14], 22, outline=accent, width=3)
    d.rounded_rectangle([14, 14, W - 14, 84], 22, fill=P["panel"], outline=accent, width=3)
    return img, d

def _bar(d, x, y, w, cur, mx, color, label):
    d.rounded_rectangle([x, y, x + w, y + 22], 8, fill=(15, 14, 30), outline=P["panel_edge"])
    fill = int(w * max(0, min(1, cur / max(1, mx))))
    if fill > 6: d.rounded_rectangle([x, y, x + fill, y + 22], 8, fill=color)
    d.text((x + 8, y + 2), f"{label} {int(cur):,}/{int(mx):,}", font=_font(15), fill=P["text"])

def render(title, subtitle="", accent=None, bars=(), stats=(), lines=(), badge=None, badge_color=None):
    """bars: [(label,cur,max,color)], stats: [(label,value)], lines: [str]"""
    accent = accent or P["accent"]
    img, d = _base(accent)
    d.text((34, 24), title[:26], font=_font(34), fill=P["text"])
    if subtitle: d.text((36, 62), subtitle[:48], font=_font(15, False), fill=P["muted"])
    if badge:
        bc = badge_color or accent
        tw = d.textlength(badge, font=_font(18))
        d.rounded_rectangle([W - 50 - tw, 30, W - 30, 66], 12, fill=bc)
        d.text((W - 40 - tw, 36), badge, font=_font(18), fill=(10, 10, 20))
    y = 104
    for label, cur, mx, color in bars:
        _bar(d, 34, y, W - 68, cur, mx, color, label); y += 34
    y += 6
    for i, (k, v) in enumerate(stats):
        col, row = i % 3, i // 3
        x = 34 + col * 250; yy = y + row * 52
        d.rounded_rectangle([x, yy, x + 235, yy + 44], 10, fill=P["panel"], outline=P["panel_edge"])
        d.text((x + 10, yy + 4), k, font=_font(13, False), fill=P["muted"])
        d.text((x + 10, yy + 20), str(v)[:20], font=_font(18), fill=P["text"])
    y += ((len(stats) + 2) // 3) * 52 + 8
    for ln in lines:
        d.text((36, y), ln[:70], font=_font(16, False), fill=P["muted"]); y += 24
    d.text((W - 150, H - 36), "KageVerse", font=_font(16), fill=P["panel_edge"])
    out = io.BytesIO(); img.save(out, "PNG"); return out.getvalue()

def _n(o): return o.get("en") if isinstance(o, dict) else str(o)

def profile(v, content):
    s = v["stats"]; race = content.races[v["race_id"]]; vil = content.villages[v["village_id"]]
    return render(v["name"], f"{_n(vil['n'])}  |  {_n(race['n'])}", badge=_n(v["rank"]["n"]),
        badge_color=RARITY_COLORS[race["rarity"]],
        bars=[("HP", v["hp"], v["max_hp"], P["hp"]), ("CHAKRA", v["chakra"], v["max_chakra"], P["chakra"]),
              ("XP", v["xp"], v["xp_next"], P["xp"])],
        stats=[("LEVEL", v["level"]), ("AGE", v["age"]), ("RYO", f"{v['ryo']:,}"), ("ATTACK", s["atk"]),
               ("DEFENSE", s["def"]), ("SPEED", s["spd"])])

def battle(state, enemy_name_en, round_no):
    p = state["units"]["player"]; e = state["units"]["enemy"]
    return render(f"{p['name']}  vs  {enemy_name_en}", f"Round {round_no}", accent=P["enemy"],
        bars=[(f"YOU HP", p["hp"], p["max_hp"], P["hp"]), ("YOU CHAKRA", p["chakra"], p["max_chakra"], P["chakra"]),
              (f"ENEMY HP", e["hp"], e["max_hp"], P["enemy"])],
        lines=["Status: " + (", ".join(s["type"] for s in p["status"]) or "-") + "   |   Enemy: " +
               (", ".join(s["type"] for s in e["status"]) or "-")])

def boss(e):
    s = e["stats"]
    return render(_n(e["n"]), _n(e["location"]), accent=P["enemy"], badge=e["kind"].upper() + f"  Lv {e['level_req']}",
        stats=[("HP", f"{s['hp']:,}"), ("ATTACK", s["atk"]), ("DEFENSE", s["def"]), ("SPEED", s["spd"]),
               ("XP", f"{e['reward']['xp']:,}"), ("RYO", "%d-%d" % tuple(e["reward"]["ryo"]))],
        lines=["Drops: " + ", ".join(d["item"] for d in e["drops"][:4])])

def item(it, upgrade=0):
    st = it["stats"]
    return render(_n(it["n"]) + (f" +{upgrade}" if upgrade else ""), it["type"].upper(), accent=RARITY_COLORS[it["rarity"]],
        badge=it["rarity"].upper(), badge_color=RARITY_COLORS[it["rarity"]],
        stats=[(k.upper(), f"+{v}") for k, v in st.items()] + [("VALUE", f"{it['value']:,}"), ("MIN LEVEL", it["min_level"])])

def jutsu(j):
    return render(_n(j["n"]), j["element"].upper() + " JUTSU", accent=RARITY_COLORS[j["rarity"]],
        badge=j["rarity"].upper(), badge_color=RARITY_COLORS[j["rarity"]],
        stats=[("POWER", j["power"]), ("CHAKRA", j["cost"]), ("COOLDOWN", j["cd"]), ("MIN LEVEL", j["min_level"]),
               ("MIN AGE", j["min_age"] or "-"), ("EFFECT", j["effect"]["type"] if j["effect"] else "-")])

def ranking(rows, title, content):
    lines = [f"#{i+1:<3} {r['name'][:16]:<16}  Lv {r['level']:<3} {_n(content.races[r['race_id']]['n'])}" for i, r in enumerate(rows[:10])]
    return render(title, "Top shinobi", accent=P["gold"], lines=lines or ["(empty)"])

def village(vil, members, pos, top):
    return render(_n(vil["n"]), f"Kage: {_n(vil['kage'])}", accent=P["gold"], badge=f"{members} ninja",
        stats=[("DEPUTY", _n(vil["deputy"])[:18]), ("MEMBERS", members), ("YOUR RANK", f"#{pos}")],
        lines=[f"#{i+1} {r['name']} (Lv {r['level']})" for i, r in enumerate(top[:5])])
