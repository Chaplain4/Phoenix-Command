# Combat Pipeline

How combat resolution flows from GUI dialog to `ShotResult`.

## Architecture

```mermaid
flowchart TD
    MainWindow --> Dialog
    Dialog --> Probabilities["CombatSimulatorProbabilities"]
    Dialog --> Simulator["CombatSimulator"]
    Simulator --> Utils["CombatSimulatorUtils"]
    Utils --> Table4["Table4AdvancedOddsOfHitting"]
    Utils --> HitLoc["Table1AdvancedDamageHitLocation"]
    Utils --> Armor["Armor.process_hit"]
    Utils --> Damage["AdvancedDamageCalculator"]
    Utils --> Blunt["Table9ABluntDamage"]
    Utils --> Table8["Table8HealingAndRecovery"]
    Simulator --> Character["Character.apply_damage"]
```

## Single Shot

```
ShotDialog
  → CombatSimulator.single_shot(shooter, target, weapon, ammo, range, exposure, shot_params, is_front)
      1. CombatSimulatorUtils.calculate_eal()           # Tables 4A–4E (book Auto Width), BA cap, 4D binary max-aim
      2. Table4AdvancedOddsOfHitting.get_hit_roll_threshold_4g(eal, ShotType.SINGLE)  # 0..99 or None; odds = (thr+1)%
      3. random roll → hit if thr is not None and roll <= thr
         Default / `CENTER_MASS` / `hr.aim_point=off`: RAW Table 4G → Table 1 (even if a preview names a body part).
         Called (`hr.aim_point=on` and region ≠ CENTER_MASS): one d100 vs `T_part` / `T_body`
         (`size_part_eff = size_exposure + (size_part_row − size_STANDING)`).
         `roll ≤ T_part` → that region; `T_part < roll ≤ T_body` → `aim_drift` tables or miss if `hr.aim_drift=off`;
         `roll > T_body` → miss. Preview numbers are host-only; guests display host `called` / `aim_region`.
      4. On hit: CombatSimulatorUtils.process_hit():
           a. Table1AdvancedDamageHitLocation.get_hit_location() (optional `force_hit_region` after called/drift)
           b. ammo.get_pen() / get_dc(); intervening cover PF (manual or map geometry)
           c. Armor.process_hit() per layer → blunt or reduced EPEN
           d. AdvancedDamageCalculator.calculate_damage() OR Table9ABluntDamage
           e. target.apply_damage() → physical_damage_total, hit_history
           f. determine_incapacitation() via Table 8
           g. Recovery data from Table 8
           h. §5.12 projectile KnockDownEffect from weapon.knock_down × location band (even if armor stops)
      5. ShotResult(..., knock_down=...)
```

Map fire also applies KD/recoil/last-shot hex to `TokenCombatRuntime` (`map_knockdown.py`) and incap/disable/CTP/HT÷20 CA via `map_wounds.py` (§2.7–2.10 / §5.13). **Incap:** same Knockout Roll indexes §5.13 effects (`PD >= 200` always gives 98% IC and uses the 200+ row); bands use strict over-KV; **KO / Stunned / Dazed** immediately drop the character `prone`, clear `braced` / `firing_stance_held` / `looking_over_cover` / aim state, and zero remaining AC for the impulse. **HT/20:** subtract from CA then Table 1E (not per impulse). **Disable:** strictly by pierced shaded organ (`Spine`/`Humerus`/…) whenever `pierced_organs` is present (`Flesh`-only hits never disable; zone-name fallback is restricted to legacy organ-less calls). **Incapacitation Time** (Table 8B phases) counts **elapsed impulses** (`incap_remaining_impulses = phases * 4` from the wounding impulse inclusive, ticked in `tick_impulse_flags`; `incap_remaining_phases` is only the rounded-up label), so a wound in the last impulse of a phase still lasts a full 4 impulses; legacy saves default to `phases * 4`. **Dazed:** waits 2 impulse advances (current + next), nested in that time, then acts at 1/2 CA. **CTP:** none for PD 0 or DT &lt; 5; Table 8A distinguishes `RR = 0` (`"00"`, 1% on roll `00`) from `None` (blank cell → auto-death) up through `DT = 100000`; surviving RR + medical aid does not re-arm CTP. Knocked Out / Stunned: skip only (no duck). Dazed / Disoriented share one default-deny white list `_NON_OFFENSIVE_OK` (move / braced move / routes / `custom_action` / `facing_change_60_120` / doors / stance changes / duck / recover / medical aid; everything else — aim, reload, draw, magazines, cock, bayonet, throw, grenades, equipment — is "no offensive actions"), and the menu is tested against that gate. Moves **and planned routes** that close on any enemy are rejected (`_apply_move` per hex; `plan_route_chain` / `plan_route_pathfind` reject at planning time via `_incap_route_closing_msg`). One-hand ALM applied at resolve; Single-shot sets `recoil_ac_owed` (§6.9). Explosive **weapons** (RPG/M79) use `explosive` kind (not thrown grenade). Immediate blast KD applied once.

**Map fire AC (`map_fire_ac.py`):** Confirm pays **owed recoil/balance first**, then **1 AC** fire; grounded without hands → refuse. Hip fire uses aim time 1 + `FIRING_FROM_THE_HIP` when no aim accumulated; aim state clears on fire; burst limited to **one per impulse**. Outside `shouldered` / `pistol_extended`, Confirm Aim time is always 1. Hand grenades: **Pick up** → **Arm** → **Throw**; launchers are weapon shots. Timed fuse defers blast via `PendingGrenadeExplosion`.

**§5.7 Master Phasing Count (MPC) fire queue:** Immediate Confirm computes `mpc_stamp` from the §5.7 **Master Phasing Table** (`1..5`, with `CA=6` mapped to `(1, 1, 2, 3, 4, 5)`) using `ac_allotted_this_impulse` and the AC index of the shot (including `recoil_ac_owed + balance_ac_owed + fire_cost_ac`), pays AC, and enqueues `PendingImpulseFire` with monotonic `enqueue_seq`. Fires stay queued until **Advance Impulse**, when host drains them in ascending `(mpc_stamp, enqueue_seq)` order (`impulse_fire_queue.py`): equal `MPC` is simultaneous (preserving FIFO declaration order within the same shooter); **Dazed / Disoriented** at `< shot_mpc` immediately cancels offensive fire (§5.13); **KO / Stunned / limb-Disable** at `0 < shot_mpc - injury_mpc <= 3` applies **−20 ALM** (`Stunned` treated like `KO` as an explicit §5.7/§5.13 extension); `> 3 MPC` or death / CNS-spine / both-arms-disabled cancels the shot; earlier non-incap/non-disable hits apply **−10 ALM**. The `<= 3 MPC` window never carries across impulse boundaries. TOF and fused-grenade paths stay on their schedulers (no double-queue).

**Fused blast + review:** If `fuse_impulses > 0`, Confirm throw must **not** apply PD immediately. Optional blast-review mods are stored on `PendingGrenadeExplosion.blast_mod_overrides`, with the throw-time derived snapshot on `blast_mod_derived`, and applied once on fuse due. Empty override lists are kept (a cleared modifier is not the same as a missing key). At detonation the package is rebuilt from the live map: non-environment mods are live minus what the GM removed, plus what the GM added; environment follows the live map only when the GM kept the throw-time environment, otherwise the GM choice stays. Saves and probes with no snapshot take the live environment. If the environment changed, the log says `Blast modifiers re-derived at detonation`. Review **Cancel** skips schedule (`blast_cancelled`). Instant explosives/AGL (fuse 0) still apply on review Confirm.

### Pending actions (carry-over)

`TokenCombatRuntime` may hold an unfinished action across impulses (`pending_action_id`, `pending_progress_ac`, `pending_total_cost_ac`, plus move `move_progress`). `refill_impulse_ac` refreshes Table 1E AC each impulse but **does not** wipe pending/move progress. Same action continues spending; a different action requires **Abandon** (progress lost) or free **Duck**. Aim Time is separate from pending and is **not** a pending action.

### Aim interrupt (book-aligned)

`clear_aim_state` on: fire/confirm, target change, move, stance/brace/look-over-cover, reload/cycle/select weapon, grenade pick/arm, free Duck, `duck_from_firing`, `change_weapon_ready`, draw/grab/pickup. Aim persists across impulses if uninterrupted.

**Aim gate (chunk 6):** Aim AC banks only in `shouldered` / `pistol_extended` (`can_accumulate_aim` / `ReadyPose.allows_aim_bank`). Outside those poses `_apply_aim` refuses with `ready_not_aiming` and spends 0 AC; the Aim menu item is omitted. Preview `build_map_shot_context` and Confirm `plan_fire_ac` force **Aim time 1** outside aiming ready even if a leftover bank or a raised preview Aim spin survived an old session. `sync_preview_from_plan` writes that effective Aim time before resolve. Fire from `high_ready` / pistol high-ready stays legal; Table 4B Hip −6 / One Hand −4 still apply. `change_weapon_ready` keeps `interrupt_aim=True`, so a leftover bank on `high_ready` clears when entering `shouldered`.

**Called shot / silhouette drift (chunk 7):** House rules default **`hr.aim_point=off`**, **`hr.aim_drift=off`** (`tables` only when explicitly on). Missing keys stay RAW. `hr.aim_drift_sigma` default `rho`; `hr.aim_drift_bins` default `geometric`. Silhouettes use geometric `θ` (`relative_azimuth_deg`), not Table 1 left/right labels. Table 1 side labels: shooter south of an east-facing target → `right_side`. Visible part `< 50 cm²` → `aim_unavailable`. Schema/model mismatch forces drift off for the session. Runtime tables: `data/drift_tables.json` + `data/silhouettes/` (`tools/gen_drift_tables.py` offline).

**Geo doors / windows / furniture (chunk 10):** Closed geo doors cut the wall span and add one leaf PF (`door_leaf`, own `element_id`). Open/Kick/Crack prefer a geo door within ~1 m. `hr.door_swing=block` refuses before AC (`door_swing_blocked`). With `hr.body_footprint=on`, Crack also refuses when the 30° leaf hits the opener, even if `hr.door_swing=off`; the same check runs again when a pending Crack finishes and refunds exactly `pending_progress_ac`, and restores `ac_spent_this_impulse` for the refunded current-impulse spend. Open/Kick from 0° or 30° are not refused for the opener. A pose already overlapping its start `door_leaf` may step clear along that leaf only. Geo climb matches hex: a closed window opens and the token lands on the far side. Furniture blocks stance/path only when `hr.body_footprint=on` and the stance height overlaps the body; climbable `z_high<=1.0` adds +2 AC. Route chain, pathfind, and `estimate_route` add that surcharge from the simulated entry pose (`_choose_entry_pose`); a furniture or `hr.body_footprint` change refreshes remaining `step['cost']`. Blast enclosure uses geo rays at 1.2 m.

**Friendly fire / simple stray (chunk 9):** `hr.friendly_fire` default `confirm` (`off` skips intervening search). Single shots walk the 3D muzzle→target line (`map_intervening_targets.py`); bodies on the shooter layer get a CENTER_MASS roll, a hit stops the shot. `ShotResult.token_id` binds knockdown/wounds to that token. `hr.stray_rounds` stays default `off`. `simple` resolves one channel only: silhouette miss (`stray_candidate`) or near-band `1 ≤ n ≤ 15`; Z51 mid-belt, `n > 15`, and `T_body is None` stay ordinary misses. The stray line continues past the target to `R_max` (max usable `range_hexes`, not PEN). Candidates use footprint support plus 0.25 m. `EAL_c` is recomputed for shooter→candidate; stray Hip −6 is added only when `FIRING_FROM_THE_HIP` is not already present (long `high_ready` / `low_ready` / `compressed` already apply it). Pistol One Hand −4 does not replace that −6.

### Duck (two actions)

| Action | Cost | When | Effect |
|--------|------|------|--------|
| **Duck** (`duck`) | 0 AC | Always | Sets `ducking` this impulse; abandons pending; clears aim + firing stance/looking |
| **Duck from Firing Stance / Looking** (`duck_from_firing`) | 1 AC | Only if `firing_stance_held` or `looking_over_cover` | Clears stance/looking; sets `ducking` |

Map fire reads `rt.ducking` into `ShotParameters.reflexive_duck_target` (−5 SA) and `reflexive_duck_shooter` (−10 SA). `ducking` clears on next `refill_impulse_ac`. Cover look/stance: `look_over_cover`, `assume_firing_stance_cover`, `assume_hip_firing_stance_cover` set `looking_over_cover` / `firing_stance_held`.

## Burst / Shotgun / Explosive Variants

| Action | Extra tables / logic |
|--------|---------------------|
| `burst_fire` | `EffectiveMinimumArc`, one shared elevation roll per burst (§3.4), proportional largest-remainder cap when Table 5A hits exceed `ROF` (house rule) |
| `three_round_burst` | `ThreeRoundBurstTable` (ceiling column `>= rb3`, Single 4G fallback for `EAL 2..-2`) |
| `shotgun_shot` | `Table5AutoPelletShrapnel`, pattern radius, proportional cap at `pellet_count` (§3.7) |
| `shotgun_burst_fire` | Shared burst elevation roll + `SALM`-preserving proportional cap + pellets |
| `explosive_weapon_shot` | Scatter (`1` hex → d6 direction `1..6`; `>1` hex → Short/Long), `ExplosiveShotResult` |
| `thrown_grenade` | Fuse, arm time, placement (`1` hex → d6 direction `1..6`) |
| `automatic_grenade_launcher_burst` | AGL auto (arc = `CombatSimulatorUtils.resolve_final_arc` = `max(arc, Table 9C effective MA)`, shared by roll, `combat_simulator_probabilities.py` and the map preview note from `preview.stance_mods`; re-enrich replaces prior `AGL auto:` notes): **exactly ROF** landings; on-target = `min(Table 5A, ROF)`; off-target = `ROF − on-target` dispersed transversely across arc (house rule); elevation fail → `ShotType.BURST` scatter + transverse arc spread |
| `explosion_damage` | Shrapnel PEN/DC + concussion per range ring |

## EAL (Effective Accuracy Level)

Central accuracy metric. Computed in `CombatSimulatorUtils.calculate_eal()` from:

- Shooter SAL (`Character.skill_accuracy_level`)
- Weapon ballistic accuracy at range
- Aim time modifier
- Stance modifiers (`SituationStanceModifier4B`)
- Visibility modifiers (`VisibilityModifier4C`)
- Target exposure (`TargetExposure` → Table 4E)
- Target defensive ALM
- Movement modifiers

## Hit Processing Detail

`CombatSimulatorUtils.process_hit()`:

1. Roll hit location from orientation (`TargetOrientation`) and exposure
2. Get penetration and damage class from ammo at range
3. Look up `target.armor_protection` for `(location, is_front)` — aggregated from all worn `Armor` pieces
4. Each armor layer: roll effective PF (Table 6D), compare to remaining penetration
5. If stopped: blunt damage via Table 9A using total blunt protection factor
6. If penetrated: `AdvancedDamageCalculator` with excess EPEN; DC=1 if effective armor protection (PEN minus remaining EPEN) exceeds EPEN
7. Apply physical damage, shock, organ piercing to `Character`
8. Incapacitation / recovery tables (Table 8)
9. Projectile Knock Down (§5.12) → optional `ShotResult.knock_down`

## Logging

Simulation methods build `log: list[str]` joined into `ShotResult.log` for display in combat log widget.

## Map-Integrated Shots

When impulse combat is active on the map, `build_map_shot_context()` / `check_los()` derive:

- Range in rule hexes (2 m) from token positions
- Target orientation from **target facing** vs shot vector → Front/Rear, Oblique, Left/Right Side
- Cross-layer LOS (elevation) and openings (windows/doors) → visible `TargetExposure` list
- Stance/brace, hex conditions, movement speeds, aim impulses

**Shot preview:** `PendingShotPreview` in `impulse_combat` is synced to all clients. Host and shooter may edit modifiers and add **custom EAL** (`ShotParameters.custom_eal_modifiers`) before Confirm. Guests of other tokens see read-only.

**Multi-target map fire:** Confirm no longer always calls `single_shot`. `map_fire_targets` suggests enemies in facing arc / shotgun pattern / blast; `map_fire_dispatch.dispatch_map_fire` routes by `fire_kind`:

| fire_kind | CombatSimulator API |
|-----------|---------------------|
| `single` | `single_shot` |
| `3rb` | `three_round_burst` |
| `burst` | `burst_fire(TargetGroup)` |
| `shotgun` | `shotgun_shot` |
| `shotgun_burst` | `shotgun_burst_fire` |
| `grenade` / `agl` / `explosive` | Placement APIs then **per-grenade** `explosion_damage` at scatter/hit hex; auto Table 5B mods |

Preview fields: `target_token_ids`, `secondary_by_primary`, `aim_q/r`, `arc_of_fire`, `continuous_burst_impulses`, `per_target`, `fire_kind`. Legacy `target_token_id` remains (= first primary).

**TOF:** if `weapon.ballistic_data.get_time_of_flight(range) > 0`, shot is queued as `PendingProjectile` with a multi-target snapshot (`kind`, target ids, aim hex, frozen params). On resolve, ranges refresh from current positions; LOS is re-checked **per target** (blocked targets miss individually). Intervening and stray lines are recomputed from positions, offsets, stances, and layers at impact; Confirm ack is not asked again. Grenade/AGL blast centers: on-target miss uses Table 5C long/short scatter; **off-target** AGL rounds use arc-wedge scatter (`scatter_off_target_in_arc`). Host may review blast modifiers (Options, default on).

**LOS at confirm:** `filter_ids_by_los` passes ammo **PEN** (same as preview) so hex-wall PF=0 does not block ballistic shots while still blocking optical-only checks. Shot preview dialog offers **Ammo** combo when the weapon has multiple types; shotgun auto defaults to pellet ammo via `default_ammo_for_weapon`.

**Token runtime:** `held_weapon_name`, `fire_mode`, aim fields, `pending_*`, `ducking`, `looking_over_cover`, cycle flag — shown on token status / combat bar.

## Key Files

| Concern | Path |
|---------|------|
| Map LOS | `phoenix_command/simulations/map_los.py` |
| Map shot context | `phoenix_command/simulations/map_shot_context.py` |
| Map fire target pick | `phoenix_command/simulations/map_fire_targets.py` |
| Map fire dispatch | `phoenix_command/simulations/map_fire_dispatch.py` |
| Intervening bodies / stray | `phoenix_command/simulations/map_intervening_targets.py`, `map_stray.py` |
| Map blast scatter / mods | `phoenix_command/simulations/map_blast.py` |
| Blast modifier review | `phoenix_command/gui/dialogs/map_blast_review_dialog.py` |
| Intervening cover | `phoenix_command/simulations/map_cover.py` (`classify_cover_for_shot_lateral`, `hr.lateral_occlusion`, side-band PF) — see §5.5 notes below |
| Impulse actions / TOF queue | `phoenix_command/simulations/impulse_combat_engine.py` |
| Shot preview UI | `phoenix_command/gui/dialogs/map_shot_preview_dialog.py` |
| Combat API | `phoenix_command/simulations/combat_simulator.py` |
| Combat internals | `phoenix_command/simulations/combat_simulator_utils.py` |
| Odds preview | `phoenix_command/simulations/combat_simulator_probabilities.py` |
| Shot parameters | `phoenix_command/models/hit_result_advanced.py` |
| Character state | `phoenix_command/models/character.py` |

### §5.5 Lateral occlusion / intervening cover (chunk 5 FAIL fixes)

- **Mixed blocked + nonblocking** (`n_visible==0`): `blocked=True` only when all three columns are `blocked`. If any column is `nonblocking` (PEN > PF), return nonblocking-style analysis (`through_cover`, full stance exposures, `lateral_table4e=None`). Optical `visibility_fraction` stays `0.0` (no clear band); ballistic shootability follows nonblocking / center-off parity.
- **Side-band PF**: `cover_pf_for_location` uses L/C/R column lists only when `lateral_table4e` is `fire_around` / `look_around`. Empty column list → PF 0 (key presence, not truthiness). Agreed columns / `hr.lateral_occlusion=off` → center-ray PF. Angle kwargs are required for side-band PF; `ShotParameters` cover facing/q/r default to `None` (facing 0 and hex 0,0 stay legal). Missing coords raise `TypeError` in `process_hit` instead of silently picking column C. `grid is None` still uses default `HexGridConfig` bearing.
- **Hit-location → column**: angle map — anatomical left (facing+90°) dotted with fire-line left normal; `>±0.38` → L/R else C. Passes `target_facing` + shooter/target qr + `grid`. Legacy orientation-string shim removed.
- **Geo ray origin**: muzzle tip from `weapon_segment` (ready + stance); hex center only when holstered / no segment / grenade `source_height`. Independent of `hr.ready_positions` (Table 4B ALM only). Preview (`build_map_shot_context`) and fire (`filter_ids_by_los` / `_params_for_target`) share `check_los_from_shooter` so dispatch LOS uses the same muzzle as the preview.
- **Muzzle Z**: cover classify / sample / PF use stance + ready `dz` (`resolve_cover_muzzle_z`); `source_height` still wins. Stored as `CoverAnalysis.muzzle_z` and `ShotParameters.cover_muzzle_z` for `process_hit`.

Rulebook paraphrases and §→code gap: [rules/README.md](rules/README.md), [rules/implementation-status.md](rules/implementation-status.md).
