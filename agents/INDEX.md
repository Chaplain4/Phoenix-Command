# Phoenix Command — Project Index

Desktop combat simulator for the **Phoenix Command** tabletop RPG. Python 3.10+, PyQt6 GUI, table-driven rules engine, shared sessions via P2P WebRTC.

## Directory Tree

```
PhoenixCommand/
├── main.py                          # App entry (QApplication + MainWindow)
├── requirements.txt                 # aiortc, websockets, zeroconf
├── build.bat                        # Windows PyInstaller onefile build
├── PhoenixCommand.spec              # PyInstaller spec (icon + bundled assets + data/)
├── data/                            # drift_tables.json + silhouettes/ (runtime JSON)

├── agents/                          # AI agent context (this folder)
│   └── rules/                       # Paraphrased PC rules + implementation gap
├── rules_pdfs/                      # Local LEG10200 / 10203 / 10209 PDFs (optional)
├── phoenix_command/
│   ├── gui/                         # PyQt6 UI
│   │   ├── main_window.py           # Session host/guest, save/load
│   │   ├── character_manager.py
│   │   ├── dialogs/                 # Combat, session (Discord signaling)
│   │   ├── widgets/                 # Combat zone, body diagram, stats, log
│   │   ├── utils/
│   │   └── assets/                  # app_icon.png/.ico + map tokens

│   ├── session/                     # Shared GameState, P2P sync, persistence
│   │   ├── game_state.py            # Root document + schema_version
│   │   ├── domains/                 # combat, map, tokens, meta
│   │   ├── serialization.py         # Character/gear JSON
│   │   ├── sync_protocol.py         # full_state, domain_delta
│   │   ├── bridge.py                # UI ↔ GameState
│   │   ├── p2p_host.py / p2p_guest.py
│   │   ├── p2p_config.py              # RTCConfiguration helper
│   │   ├── signaling_manual.py    # Discord invite/answer codes
│   │   └── relay/                   # Optional WebSocket fallback
│   ├── item_database/               # Static gear definitions
│   │   ├── weapons.py               # Cold War core + early modern; imports weapons_modern
│   │   ├── weapons_modern.py        # 1980s–2020s wave (AK-100/12, SCAR, PDWs, …)
│   │   ├── armor.py                 # Modular armor pieces
│   │   ├── grenades.py
│   │   ├── equipment.py
│   │   └── character_templates.py
│   ├── models/                      # Domain dataclasses
│   │   ├── character.py
│   │   ├── gear.py
│   │   ├── enums.py
│   │   ├── hit_result_advanced.py
│   │   ├── hit_result_simple.py
│   │   └── recovery.py
│   ├── geometry/                    # Free-map meters (GeoWorld) + los crossings
│   │   ├── primitives.py            # Vec2/Segment/Polygon, eps ≥ 0.01px quantum
│   │   ├── spatial_index.py         # Hex buckets
│   │   ├── world.py                 # GeoWorld.from_layer + cache key (revision, layer_id, grid)
│   │   ├── los.py                   # crossings_between (meters, world.eps_m)
│   │   └── placement.py             # can_stand / can_enter / can_rotate, token world position
│   ├── simulations/                 # Combat resolution engine
│   │   ├── combat_simulator.py
│   │   ├── combat_simulator_utils.py
│   │   ├── combat_simulator_probabilities.py
│   │   ├── called_shot.py / aim_regions.py / aim_drift.py
│   │   └── character_generator.py
│   └── tables/                      # Phoenix Command rule tables
│       ├── core/                    # Tables 1–5, 8
│       ├── advanced_damage_tables/  # Tables 1–64 damage data
│       └── advanced_rules/          # Blunt damage, min arc, 3RB
└── tests/                           # pytest (mirrors source layout)
    ├── session/                     # GameState serialization, sync protocol
    └── geometry/                    # GeoWorld round-trip, house_rules sync, LOS/PF baseline
```

## Module Purposes

| Module | Path | Role |
|--------|------|------|
| **gui** | `phoenix_command/gui/` | Character CRUD, combat dialogs, session host/join, combat zone DnD |
| **session** | `phoenix_command/session/` | `GameState`, P2P sync, save/load, UI bridge |
| **geometry** | `phoenix_command/geometry/` | Free-map primitives + `GeoWorld` (meters); `placement.py` — body footprint / hex capacity / furniture; `door_leaf` segments |
| **models** | `phoenix_command/models/` | `Character`, gear hierarchy, combat results, enums |
| **simulations** | `phoenix_command/simulations/` | `CombatSimulator` API; called by dialogs and tests |
| **tables** | `phoenix_command/tables/` | Encoded rule tables (accuracy, hit location, damage, healing) |
| **item_database** | `phoenix_command/item_database/` | Static `Weapon`, `Armor`, `Grenade`, `Gear`, template `Character` instances |

## Key Files

### GUI (`phoenix_command/gui/`)

| File | Description |
|------|-------------|
| `main_window.py` | Shell UI; session host/guest; character CRUD (add/edit/remove); `_notify_game_state_changed()`. `_combat_engine()` reads view tokens/IC only; host/solo mutate paths sync view→bridge via `_sync_combat_bridge_from_view()`. UI language is local QSettings `ui/language` (`en`/`ru`); `retranslate()` applies Options → Language without restart |
| `dialogs/session_dialog.py` | Host/Join session — Discord invite/answer; host multi-guest slots |
| `dialogs/character_dialog.py` | Create/edit character (manual, random, template) |
| `dialogs/equipment_dialog.py` | Browse `item_database`, add/remove gear |
| `dialogs/shot_dialog.py` | Single shot → `CombatSimulator.single_shot()` |
| `dialogs/shotgun_dialog.py` | Shotgun → `CombatSimulator.shotgun_shot()` |
| `dialogs/three_round_burst_dialog.py` | 3RB → `CombatSimulator.three_round_burst()` |
| `dialogs/burst_fire_dialog.py` | Full-auto → `CombatSimulator.burst_fire()` |
| `dialogs/shotgun_burst_fire_dialog.py` | Auto shotgun burst |
| `dialogs/explosive_weapon_dialog.py` | RPG/launcher |
| `dialogs/thrown_grenade_dialog.py` | Hand grenade |
| `dialogs/auto_grenade_launcher_dialog.py` | AGL burst |
| `dialogs/explosion_damage_dialog.py` | Direct blast damage |
| `widgets/combat_zone.py` | Drag-drop combat participants |
| `widgets/body_diagram.py` | Visual hit history + armor overlay |
| `widgets/body_zones.py` | `AdvancedHitLocation` → polygon regions |
| `widgets/stats_display.py` | Derived character stats |
| `widgets/combat_log.py` | Color-coded combat log; serializable entries for sync (`msg_key` + EN `message`) |
| `i18n/` | Local EN/RU chrome via `tr(key)` and `i18n/{en,ru}.json`; language is never synced or saved in `GameState`. Combat Log / preview / nack render keys locally |

### Session (`phoenix_command/session/`)

| File | Description |
|------|-------------|
| `game_state.py` | `GameState`, `SCHEMA_VERSION`, `revision` |
| `domains/combat_state.py` | Characters JSON, combat zone, log lines |
| `domains/map_state.py` | Hex map layers, walls, obstacles, conditions, **`geometry`** (`GeoWall`/`GeoBody`) |
| `domains/session_meta.py` | Roster, action catalog, **`house_rules`** |
| `domains/house_rules.py` | Defaults / merge for free-geometry and aim house rules |
| `domains/impulse_combat_state.py` | Phase/impulse clock, token runtime, pending shot/projectile |
| `domains/token_state.py` | Token placements, side, player control |
| `serialization.py` | Character/gear/GameState ↔ JSON |
| `sync_protocol.py` | `full_state`, `domain_delta`, chunking |
| `bridge.py` | Capture/apply UI state |
| `publisher.py` | Host debounced broadcast (`QTimer`, GUI thread) |
| `p2p_host.py` / `p2p_guest.py` | WebRTC in QThread; host uses multi-guest `PeerSlot` |
| `p2p_config.py` | `create_peer_connection()` — use `RTCConfiguration`, not dict |
| `signaling_manual.py` | Discord SDP codes |
| `persistence.py` | Save/load session + map (`MAP_SCHEMA_VERSION` **4**) / character files |
| `relay/server.py` | Optional WebSocket relay |

See [session-networking.md](session-networking.md) for connect flow and agent tips.

### Models (`phoenix_command/models/`)

| File | Description |
|------|-------------|
| `character.py` | Attributes, equipment (`add_gear` deep-copies templates), `apply_damage()` |
| `gear.py` | `Gear`, `AmmoType`, `Weapon`, `Armor`, `Grenade`; ballistic/explosive data |
| `enums.py` | All game enumerations |
| `hit_result_advanced.py` | `ShotParameters`, `ShotResult`, `DamageResult`, explosive results |
| `recovery.py` | `Recovery` with healing time and aid chances |

### Simulations (`phoenix_command/simulations/`)

| File | Description |
|------|-------------|
| `combat_simulator.py` | Public combat API (single shot through explosion damage) |
| `combat_simulator_utils.py` | EAL, hit processing, armor, pellets, shrapnel, incapacitation |
| `combat_simulator_probabilities.py` | Pre-roll odds for dialog previews |
| `character_generator.py` | 3d6 rolls and `Character` factory |
| `map_fire_targets.py` | Arc / shotgun pattern / blast token candidates from map |
| `map_blast.py` | Scatter hex centers + Table 5B `derive_blast_modifiers`; geo enclosure rays at 1.2 m |
| `map_doors.py` | Geo door reach, swing arc, leaf segment, window landing |
| `map_fire_dispatch.py` | `PendingShotPreview` → `CombatSimulator` multi-target routes |
| `map_intervening_targets.py` | 3D fire-line bodies for friendly fire (chunk 9) |
| `map_stray.py` | Simple stray past the target when `hr.stray_rounds=simple` |
| `map_knockdown.py` | Map KD / recoil / second-shot aim onto `TokenCombatRuntime` |
| `map_wounds.py` | Map incap, disables, CTP survival, HT/20 CA (§2.7–2.10 / §5.13) |
| `map_fire_ac.py` | Confirm-shot AC gate; hip from firing stance (not aim AC) |
| `map_route.py` | Multi-impulse route chain + A*; optional `step_extra` adds climb +2 from the simulated pose; passability cache `(q,r,stance,facing)` + revision |
| `shot_timing.py` | §5.7 MPC + §9.1 non-fire free actions |
| `impulse_fire_queue.py` | §5.7 same-impulse deferred fire queue (MPC order) |
| `grenade_fuse.py` | Cook-off / fuse remaining / consume gear |
| `equipment_mount.py` / `catalog_side_effects.py` | Table 7B equipment + reload/draw/window |
| `impulse_combat_engine.py` | Host AC spend: move, facing, routes, doors, stance, aim, 7B |
| `hex_frame.py` / `hex_tactical.py` | Screen-CW edges, bearing, line_hexes, facing; Table 1 left/right; silhouette θ |
| `called_shot.py` / `aim_regions.py` | `T_part`/`T_body`, `size_part_eff`, CENTER_MASS vs called regions |
| `aim_drift.py` | Load drift JSON, pick silhouette, resolve table drift |

### Tables (`phoenix_command/tables/`)

| File | Description |
|------|-------------|
| `core/table1_character_generation.py` | Base speed, SAL, combat actions, impulses, defensive ALM |
| `core/table4_advanced_odds_of_hitting.py` | EAL components, odds (Tables 4A–4G) |
| `core/table5_auto_pellet_shrapnel.py` | Pellet/shrapnel hit counts |
| `core/table8_healing_and_recovery.py` | Incapacitation and recovery |
| `advanced_damage_tables/tables_data.py` | Raw damage data (Tables 1–64) |
| `advanced_damage_tables/advanced_damage_calculator.py` | PEN/DC → damage, shock, organ piercing |
| `advanced_damage_tables/table_1_get_hit_location.py` | Roll → `AdvancedHitLocation` |
| `advanced_rules/blunt_damage.py` | Table 9A blunt trauma when armor stops penetration |
| `advanced_rules/effective_min_arc.py` | Burst fire minimum arc |
| `advanced_rules/three_round_burst.py` | 3RB hit distribution |

## Combat Entry Points

```
main.py → MainWindow → Combat menu → Dialog
  ├── CombatSimulatorProbabilities.*  (preview odds)
  └── CombatSimulator.*               (execute resolution)
```

See [combat-pipeline.md](combat-pipeline.md) for the full single-shot and burst flows.

## Session Entry Points

```
MainWindow (host)
  → GameStateBridge.capture_from_window()
  → GameStatePublisher → P2PSessionHost.broadcast_message(full_state)
  → Guest: P2PSessionGuest → apply_message_to_state() → GameStateBridge.apply_to_window()
```

Signaling: manual invite/answer codes via Discord (`signaling_manual.py`). Game data never goes through Discord.

See [session-networking.md](session-networking.md).

### `CombatSimulator` methods

| Method | Combat type |
|--------|-------------|
| `single_shot` | One aimed shot |
| `shotgun_shot` | Pellet pattern, multi-target |
| `burst_fire` | Full-auto elevation + multi-target |
| `three_round_burst` | 3RB |
| `shotgun_burst_fire` | Auto shotgun |
| `explosive_weapon_shot` | RPG/launcher accuracy + scatter |
| `thrown_grenade` | Hand grenade placement |
| `automatic_grenade_launcher_burst` | AGL burst |
| `explosion_damage` | Shrapnel + concussion in blast |

## Item Database

See [item-database.md](item-database.md) for details.

| File | Export | Count |
|------|--------|-------|
| `weapons.py` | Individual weapon/ammo constants | Hundreds |
| `armor.py` | `armor` list | 21 pieces |
| `grenades.py` | Individual grenade constants | ~15 |
| `equipment.py` | `EQUIPMENT_LIST` | 14 generic gear items |
| `character_templates.py` | `character_templates` list | 8 pre-built fighters |

## Tests

```bash
pytest                          # all tests
pytest tests/session/             # GameState serialization, sync protocol
pytest tests/models/            # gear, armor, weapons
pytest tests/simulations/       # character generator, armor stacking
pytest tests/tables/            # rule tables
pytest tests/gui/               # hex geometry, token presets, offscreen widget tests
```

`tests/gui/conftest.py` autouse teardown closes + `deleteLater`s all top-level widgets (and joins P2P threads) so later modules’ `processEvents` cannot hit leftover GUI objects (BUG-2026-12-07-02).

| Path | Focus |
|------|-------|
| `tests/models/test_gear.py` | `AmmoType`, `Armor`, `Weapon`, `Grenade` |
| `tests/simulations/test_character_armor.py` | `Character.armor_protection` stacking |
| `tests/simulations/test_character_generator.py` | 3d6 generation, encumbrance |
| `tests/tables/advanced_damage_tables/` | Damage calculator, hit location, table data |
| `tests/tables/advanced_rules/test_blunt_damage.py` | Table 9A blunt damage |
| `tests/session/test_serialization.py` | Character/gear/GameState round-trip |
| `tests/session/test_sync_protocol.py` | domain_delta, revision filtering |
| `tests/session/test_transport_chunking.py` | Chunk size / base64 under 64 KiB |
| `tests/session/test_publisher.py` | Debounce + single `publish_now` |
| `tests/session/test_p2p_host_slots.py` | Multi-guest slot routing + inbound RX |
| `tests/session/test_p2p_guest_bootstrap.py` | Answerer already-open + send queue |
| `tests/session/test_webrtc_loopback.py` | In-process aiortc HELLO/INTENT uplink |
| `tests/session/test_guest_move_intent.py` | Pending move continue / ownership |
| `tests/session/test_qa_auto_hello.py` | QA auto-hello default off |
| `tests/session/test_bridge.py` | Capture/apply; clear tokens when None |
| `tests/simulations/test_map_blast_modifiers.py` | Scatter hexes, Table 5B auto modifiers |
| `tests/simulations/test_chunk9_z18_friendly_fire.py` | Z18 intervening friendly fire |
| `tests/simulations/test_chunk9_z30_stray.py` | Z30 simple stray channels and EAL |
| `tests/simulations/test_chunk10_doors.py` | Geo door leaf PF, Z8 swing, Z9 passage, 30° |
| `tests/simulations/test_chunk10_windows_furniture.py` | Geo windows, furniture collision, climb +2 AC |
| `tests/simulations/test_chunk10_blast.py` | Geo enclosure rays, open door, live fuse state |
| `tests/simulations/test_chunk10_route_climb.py` | Route preview/pathfind climb +2 AC and estimate refresh |
| `tests/gui/` | Offscreen PyQt6 widget tests (`QT_QPA_PLATFORM=offscreen`): fire/cover PF dialogs, map dialogs, combat log/zone, HexMapView state, EN/RU i18n; plus hex geometry and token presets |

**Gap:** No `CombatSimulator` end-to-end dice tests, no mouse/paint/DnD E2E GUI, no live P2P/ICE. Map brush/gizmo still manual: [manual-test-map-combat.md](manual-test-map-combat.md). QA bot inbox: [qa-bridge.md](qa-bridge.md). Free-geometry chunk tracker: [geo-scope-progress.md](geo-scope-progress.md) (`tools/qa_bridge_notify_chunk.py` → READY + webhook).

## Key Enums (`phoenix_command/models/enums.py`)

| Enum | Use |
|------|-----|
| `AdvancedHitLocation` | Primary hit location; links damage tables, armor zones, body diagram |
| `TargetExposure` | Target size ALM (Table 4E) |
| `TargetOrientation` | Front/rear/oblique/side — drives hit location table |
| `SituationStanceModifier4B` | Shooter stance ALM |
| `VisibilityModifier4C` | Lighting/scope/smoke ALM |
| `ShotType` | `SINGLE`, `BURST` |
| `ArmorMaterial` | Kevlar, steel, ceramics; degradation on hit/penetration |
| `Caliber`, `WeaponType`, `Country` | Weapon DB taxonomy |
| `IncapacitationEffect` | `NONE` → `KNOCKED_OUT` |

## Core Dataclasses

| Type | File | Key fields |
|------|------|------------|
| `Character` | `character.py` | `strength`…`agility`, `gun_combat_skill_level`, `equipment`, `hit_history`; derived: `armor_protection`, `skill_accuracy_level`, `encumbrance` |
| `Weapon` | `gear.py` | `ballistic_data`, `aim_time_modifiers`, `full_auto`, `ammunition_types` |
| `AmmoType` | `gear.py` | `ballistic_data`, `get_pen()`, `get_dc()` |
| `Armor` | `gear.py` | Layered protection per `(AdvancedHitLocation, is_front)`, `process_hit()` |
| `ShotParameters` | `hit_result_advanced.py` | Stance, visibility, orientation, movement modifiers; called `aim_region` / house-rule stamps |
| `ShotResult` | `hit_result_advanced.py` | `hit`, `eal`, `odds`, `damage_result`, `log`; map `token_id`; stray `stray_candidate` / `near_band` / centroids |
| `GameState` | `session/game_state.py` | `combat`, `map`, `tokens`, `impulse_combat`, `meta`, `revision` |

## Agent Navigation Tips

1. Combat logic is in `simulations/`, not GUI — dialogs are thin wrappers.
2. Rules are in `tables/` — table numbers appear in enum strings (e.g. `"Table 64)"` → `TablesData.TABLES_DATA[64]`).
3. New gear: add constants in `item_database/`, register in export list (`armor`, `character_templates`, etc.).
4. Armor uses shared location lists (`iotv_front_vital`, `collar_locs`, `helmet_locs`) — reuse for new kits.
5. `Armor.gost_class` / `nij_class` are computed from max PF across all zones, not from description text.
6. Shared sessions: host-authoritative; sync `GameState`, not raw `CombatSimulator` calls.
7. `aiortc`: always `create_peer_connection()` from `p2p_config.py`.
8. Hex map + impulse combat: see [map-hex-editor.md](map-hex-editor.md) and [combat-pipeline.md](combat-pipeline.md); use `domain_delta` for small map/token updates.
9. Tabletop rules paraphrases and gap analysis: [rules/README.md](rules/README.md), [rules/implementation-status.md](rules/implementation-status.md).

## Related Docs

- [rules/README.md](rules/README.md) — Phoenix Command rulebook paraphrases (agents)
- [rules/implementation-status.md](rules/implementation-status.md) — § → code status + realism backlog
- [session-networking.md](session-networking.md) — P2P, GameState domains, Discord signaling
- [combat-pipeline.md](combat-pipeline.md) — combat resolution flow
- [item-database.md](item-database.md) — gear catalog
- [map-hex-editor.md](map-hex-editor.md) — hex map editor and combat glue
