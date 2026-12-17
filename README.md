# KageVerse — Naruto-inspired Telegram MMORPG

Status: **stage 1** (core), **stage 2** (power systems) and **stage 3** (social / competitive) are implemented.
Stage 4 (endgame) is designed for but not started: the hooks exist (`resist` in the engine, `skill_power_cap`, the generic
requirement checker, the data-driven abilities / items / bosses).

## Stage 2 — power systems (original names, canon-free)
| System | Where |
|---|---|
| **Cinder Eye** hereditary eye (Uchiha only): 5 stages, 5 Prism patterns, Eternal Prism | `services/power.py::EyeService`, `data/eyes.json` |
| **Great Beasts** (9): shared-HP world raids, sealing window, one host per beast, one beast per host, extraction + 3h lock, 4 mastery stages | `services/power.py::BeastService`, `services/raid.py`, `data/beasts.json` |
| **Legendary bosses** (8): timed spawns, shared HP, drop tables | `services/raid.py`, `data/legends.json` |
| **Special abilities** (eye / beast powers) with real mechanics: silence, reflect, drain, pierce, phase, cleanse, HP cost | `combat/engine.py`, `data/abilities.json` |
| Claim-once **reward box** (bosses, wars, seasons, heists) | `services/raid.py::RewardService` |

Raid anti-abuse: per-fight damage cap, attempts per spawn, cooldown, minimum contribution for any reward, atomic kill (a boss can
be finished and paid exactly once), atomic seal race (losing the race refunds the seal).

## Stage 3 — social / competitive
| System | Where |
|---|---|
| Village government: roles + permissions, laws, tax, treasury, elections (candidacy fee, voter-age / level checks), Kage-announced missions paid from escrow | `services/social.py::GovService` |
| Treason (Kage duel / forbidden mission / strikes), expulsion, defection (the only way to change villages) | `GovService` |
| Village wars and band-vs-village wars: declare, prepare, PvP fights, points, prizes, history, war-service law | `WarService` |
| Outlaw bands (max 2 world-wide, 5 members): missions, treasury, raids, heists | `BandService` |
| PvP: challenges, simultaneous rounds with deadline, AFK forfeit, Elo rating, seasons with rank rewards | `services/pvp.py` |

One rating system serves duels, wars and Kage eligibility. Rogues lose village perks (applied in `derive`).

## Data / config
Everything tunable lives in `kageverse/data/*.json` (`social.json` for stage 3, `beasts.json`, `legends.json`, `eyes.json`,
`abilities.json`). Texts: `i18n/{fa,en}.json` + `i18n/{fa,en}_p23.json` (same placeholders in both).
The DB migrates in place (`schema_version` 1 → 2, additive only); phase-1 saves are preserved.

## Run
```
pip install -r requirements.txt
KV_BOT_TOKEN=... KV_DB=kageverse.db python -m kageverse
pytest -q
```
The bot process also runs a 20-second sweeper that resolves overdue PvP rounds and notifies both players.
