# KageVerse — Naruto Universe Telegram MMORPG
Phase 1: **KageVerse — Core MMORPG**.

## Run
    pip install -r requirements.txt
    export KV_BOT_TOKEN=... KV_ADMIN_IDS=123,456
    python main.py
    # tests (stdlib only): cd tests && PYTHONPATH=.. python -m unittest discover

## Architecture
- `kageverse/combat/engine.py` — pure turn engine (N units/teams: ready for PvP, group bosses, wars).
- `kageverse/services/` — Character/Race/Village, Inventory/Item/Economy/Jutsu, Boss/Combat, Mission, Log, Player.
  Sensitive operations run in one `BEGIN IMMEDIATE` transaction with guarded `UPDATE ... WHERE` statements.
- `kageverse/ui/controller.py` — framework-free panels; `bot/app.py` only renders them (aiogram 3).
- `kageverse/ui/design.py` + `cards.py` — design system and PNG cards.
- `kageverse/data/*.json` — every number: races + roll weights, villages, jutsu, items, enemies/bosses/drops, missions, XP curve, upgrade table, economy.
- `kageverse/i18n/{fa,en}.json` — all UI text. Content names live in the data files as `{fa,en}`.

## Adding content (no code changes)
New race/jutsu/item/boss/mission = add an object to its JSON file; `tests` validate references and translations.
Roll odds: `weight / sum(enabled weights)`; `otsutsuki` exists but `enabled:false` until phase 4.

## Economy / anti-abuse
Sell price is 40% of value (always below buy). Rewards come only from timed missions, per-enemy cooldowns and daily attempt caps.
Upgrades are the main Ryo/material sink with falling success chance. Every reward/spend is logged (`logs`).
Battle rewards are paid once (`status='active'` guard); buttons carry a turn/quantity nonce so repeated clicks are rejected.
