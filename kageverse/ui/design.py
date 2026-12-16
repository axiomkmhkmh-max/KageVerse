"""KageVerse design system: palette, icons, bars, spacing rules shared by text panels and image cards."""
PALETTE = {
    "bg_top": (18, 16, 36), "bg_bottom": (46, 18, 44), "panel": (30, 27, 56), "panel_edge": (120, 70, 150),
    "text": (240, 236, 250), "muted": (160, 152, 190), "accent": (255, 120, 60), "gold": (255, 200, 80),
    "hp": (220, 60, 70), "chakra": (70, 140, 255), "xp": (130, 220, 120), "enemy": (190, 60, 190),
}
RARITY_COLORS = {"common": (170, 170, 180), "rare": (80, 150, 255), "epic": (190, 90, 240),
                 "legendary": (255, 190, 50), "special": (255, 90, 90)}
ICON = {
    "hp": "❤️", "chakra": "🔵", "atk": "⚔️", "def": "🛡", "spd": "💨", "ryo": "💰", "xp": "✨",
    "level": "⭐", "age": "🎂", "village": "🏯", "race": "🧬", "rank": "🎖", "boss": "👹", "mob": "🥷",
    "jutsu": "🌀", "item": "🎒", "shop": "🏪", "mission": "📜", "ranking": "🏆", "profile": "🥷",
    "back": "⬅️", "refresh": "🔄", "lock": "🔒", "ok": "✅", "warn": "⚠️", "time": "⏳", "weapon": "🗡", "armor": "🧥",
    "fire": "🔥", "water": "💧", "wind": "🌪", "lightning": "⚡", "earth": "🪨",
    "common": "⚪", "rare": "🔵", "epic": "🟣", "legendary": "🟡", "special": "🔴",
}
def bar(cur, mx, width=10):
    mx = max(1, mx); n = max(0, min(width, round(width * cur / mx)))
    return "▰" * n + "▱" * (width - n)
def fmt(n): return f"{int(n):,}"
def fmt_time(secs):
    secs = max(0, int(secs)); h, r = divmod(secs, 3600); m, s = divmod(r, 60)
    return f"{h}h {m}m" if h else (f"{m}m {s}s" if m else f"{s}s")
