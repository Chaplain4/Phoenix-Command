# Shared Session & P2P Networking

Host-authoritative shared game space over the internet. Combat logic stays on the host; guests receive synchronized `GameState` snapshots.

## Architecture

```
MainWindow (host)
  ├── GameStateBridge.capture_from_window()
  ├── GameStatePublisher → full_state on change (QTimer, GUI thread)
  └── P2PSessionHost (QThread, aiortc)
        ├── PeerSlot per guest (pc + channel + MessageTransport + player_id)
        ├── signaling_manual: invite/answer codes (Discord)
        └── data channel → guests (broadcast or send_to_player)

MainWindow (guest)
  ├── P2PSessionGuest → set_hello_credentials before connect
  ├── bootstrap on datachannel (handles answerer already-open)
  ├── unique player_id (uuid) for token ownership
  ├── player_intent for owned token actions (host validates)
  └── GameStateBridge.apply_to_window() (read-only characters/combat menu; map combat for owned tokens)
```

`MainWindow._combat_engine()` builds the impulse engine from **view** tokens and `impulse_combat` only. It does not write `bridge.state`. Guest `apply_to_window` can therefore apply host `impulse_combat` after `set_token_state` refreshes the combat bar (providers used to copy the guest’s old IC over the incoming snapshot). Host/solo mutate paths copy view → bridge with `_sync_combat_bridge_from_view()` before reading `bridge.state.impulse_combat` / `tokens`. Guest UI providers and hint/preview reads never sync. Host publish still uses `capture_from_window`.

**Signaling** (kilobytes SDP via Discord) is separate from **game data** (JSON `GameState` over P2P data channel).

**Threading rule:** aiortc callbacks run on the WebRTC worker thread. They must only `emit` Qt signals; handlers that touch widgets are connected with `QueuedConnection` (see `message_received` on host/guest).

**Answerer already-open:** aiortc may set the guest datachannel to `open` *before* emitting `datachannel`. Guest must bootstrap (HELLO + REQUEST_STATE) when `readyState == "open"` on receipt — do not wait only for `@channel.on("open")`.

**Send queue:** `P2PSessionGuest.send_message` never silent-drops; messages queue until the channel is open, then flush. Failures emit `send_failed`.

## GameState Domains

| Domain | File | Contents |
|--------|------|----------|
| `combat` | `domains/combat_state.py` | characters, combat zone, log |
| `map` | `domains/map_state.py` | multi-layer hex map, terrain, conditions |
| `tokens` | `domains/token_state.py` | token placements, side, control |
| `impulse_combat` | `domains/impulse_combat_state.py` | phase/impulse clock, token runtime (KD/recoil/last-shot hex, firing stance). **`selected_token_id` is local UI only** — omitted from sync so guests keep their own shooter selection |
| `meta` | `domains/session_meta.py` | players roster, action catalog, **`house_rules`** (free-geometry toggles; defaults in `domains/house_rules.py`) |

Root: `game_state.py` — `schema_version`, `revision`, domain aggregation.

### Local language vs synced strings

UI language lives only in local QSettings (`ui/language`). It is not stored in `GameState`, `house_rules`, or the session protocol. Host writes English `message` / `reason` / `notes` as fallback and, when available, machine keys (`msg_key`/`msg_args`, `reason_key`/`reason_args`, `note_keys`). Guests and a later load on a RU machine render `tr(key)` locally. Old clients and saves without keys keep showing the stored English text. Protocol codes such as `friendly_fire_unconfirmed` and `door_swing_blocked` stay machine ids; the guest status line uses the local phrase. Detailed Log simulator dumps stay English.

### House rules (chunk 1)

- Keys: `geometry.los` (default `on`), `hr.weapon_sweep` (`block`), `hr.token_obstacles` (`all`), `hr.ready_positions` (`on`), `hr.lateral_occlusion` (`on`). Chunk 7: `hr.aim_point` (`off`), `hr.aim_drift` (`off` / `tables`), `hr.aim_drift_sigma` (`rho` or `fixed:<σ>`), `hr.aim_drift_bins` (`geometric` / `table1`), `hr.stray_rounds` (`off` / `simple`). Chunk 8: `hr.body_footprint` (`off`/`on`), `hr.hex_capacity` (`off`/`geometric`). Chunk 9: `hr.friendly_fire` (`off`/`confirm`, default `confirm`). Chunk 10: `hr.door_swing` (`off`/`warn`/`block`, default `off`) before `hr.lateral_occlusion`; last key remains `hr.lateral_occlusion`. Geo door leaf/`angle_deg` and furniture `climbable` travel in map geometry (`full_state` and session save). Guest `open_door` with a blocked swing and `hr.door_swing=block` NACKs `door_swing_blocked`. Guest `crack_door` NACKs `door_swing_blocked` when the 30° leaf hits the opener and `hr.body_footprint=on`. `PendingGrenadeExplosion` serializes `blast_mod_overrides` and `blast_mod_derived`, including empty lists. Missing keys merge to defaults. Token `offset_x`/`offset_y` travel in token placements (`full_state` and session save). GUI Options → Free-geometry LOS writes `meta.house_rules` and syncs; combat LOS/cover requires `house_rules`+`revision` kwargs (`los_call_kwargs`). Session JSON may store `drift_schema` / `drift_model`; mismatch forces `hr.aim_drift=off`.
- Live in `SessionMeta` / session JSON / `full_state` only — **never** in map files.
- Host values in `full_state` win; guests apply host payload and do not re-apply local defaults over host keys.
- `MapLayer.geometry` rides with `map` in the same snapshot; `GameState.revision` invalidates `GeoWorld` caches (callers pass revision into `GeoWorld.from_layer`).

## Sync Protocol (`sync_protocol.py`)

| Message | Use |
|---------|-----|
| `full_state` | Guest join, reconnect, host publish |
| `domain_delta` | JSON Patch on one domain (protocol ready; MVP always sends `full_state`) |
| `request_state` | Guest asks host for full snapshot |
| `player_hello` | Guest → host: `player_id`, `display_name`, `client_id` (after data channel opens) |
| `hello_ack` | Host → **that** guest: host-assigned `player_id` + `client_id`; only this ack lets the guest adopt/persist that id |
| `player_intent` | Guest → host: combat action request (host validates against the slot-bound `player_id`) |
| `intent_nack` | Host → **that** guest: `intent_id`, `reason`, `player_id` (addressed via `send_to_player`) |
| `chunk` | Large payloads via `transport.py` (base64, `CHUNK_SIZE` 32 KB) |

MVP sends `full_state` on every host change (debounced 80 ms via `QTimer`).

## Multi-guest slots

`P2PSessionHost` keeps a `dict[slot_id, PeerSlot]`. Each **New Invite** creates a fresh `RTCPeerConnection` + offer. Host dialog binds an answer to the selected slot. After `player_hello`, the slot stores `player_id` for addressed nacks.

Guest generates `player_id = guest-{uuid8}` locally (not hardcoded `guest-0`).

## Guest move — pending carry-over

- Move spends AC; with insufficient AC the token stays on the start hex with `pending` / `move_progress`.
- **Next Impulse does not finish a pending move.** Guest must Do Action → Move (same target) each impulse until the hex changes.
- Host combat log records guest intent results; guest statusBar hints **Continue Move** when selected token has pending move.

## Manual network combat checklist

Full host+guest combat scenarios **S1–S20** (Controlled-by precondition, guest shot, nacks, disconnect): see [manual-test-map-combat.md](manual-test-map-combat.md) section **S**.

Assign `controlled_by` in Map **Edit** before Combat — guest cannot edit tokens.

Guest `open_shot_preview` / `confirm_shot` intents run on the host **without** host-side gear/blast modals (`interactive=False`). Guest Declare Shot may show **Fire with** locally and send `fire_with` / `gear_name` in intent args; host honors them without a host-side dialog. Failed confirm sends `intent_nack`; guest keeps the shot dialog open via `reject_confirm_keep_open`.

Friendly fire (chunk 9): host enrich writes `PendingShotPreview.intervening` and syncs it in `full_state`. The guest warns from that list and does not recompute the line as authority. Confirm with friendlies and `hr.friendly_fire=confirm` needs `friendly_fire_ack: true`. Missing ack NACKs `friendly_fire_unconfirmed` before AC spend and before preview clear (`muzzle_blocked` still wins first). TOF impact recomputes the line and does not open a second dialog.

### Load Session while hosting

Guests reject `full_state` when `revision <=` their clock. **Load Session** while hosting:

1. Clamps file revision to the live host clock (`clamp_loaded_revision`) then publishes immediately so connected guests receive map/tokens/characters past empty connect/hello churn.
2. Preserves live `meta.players` / `connected_guests` / `host_name` (`apply_live_host_roster`) so Token Properties **Controlled by** still lists joined guests after mid-session Load. Orphan token owners found in `token_state.placements` are also listed there so abandoned tokens remain reassignable.
3. Does not serialize `guest_identities`; the in-memory host registry survives Load through `apply_live_host_roster` when the same host process is running, otherwise `player_id_for_client_id` re-derives the same player id on the next hello.

Guest statusBar: empty tokens+characters show `synced rN — empty session (waiting for host Load Session / map)` instead of a bare `synced revision N`.

Happy path setup: **Load map/session → Host → Join → Controlled by → Combat**. Mid-session Load after hello is supported once roster+revision fixes are in the running process (restart app after pull).

## QA flags (opt-in only)

| Env | Default | Effect |
|-----|---------|--------|
| `PC_QA_AUTO_HELLO` | off | If `1`, host synthesizes `guest-0`/`GuestTester` and may auto-assign a free token |
| `PC_DEBUG_P2P` | off | Extra debug logs on host RX |

Do **not** default these on in production.

## Key Modules

| File | Role |
|------|------|
| `serialization.py` | `Character`, gear (ref + armor delta), `GameState` ↔ JSON |
| `gear_registry.py` | Resolve gear templates from `item_database` by `name` |
| `bridge.py` | UI ↔ `GameState` capture/apply (`tokens=None` clears guest tokens) |
| `publisher.py` | Host debounced publish (`QTimer` on GUI thread) |
| `persistence.py` | Save/Load **session** JSON (`GameState`, including `impulse_combat`). Map files (`save_map_file`) do **not** store combat runtime. |
| `p2p_config.py` | `RTCConfiguration` + `create_peer_connection()` |
| `p2p_host.py` / `p2p_guest.py` | WebRTC data channel in `QThread` |
| `signaling_manual.py` | base64+zlib SDP codes for Discord |
| `relay/server.py` | Optional WebSocket fallback (~symmetric NAT) |
| `relay_client.py` | Outbound relay client |

## GUI Entry Points

| Menu | Handler | File |
|------|---------|------|
| File → Host Session | `_host_session()` | `main_window.py` |
| File → Join Session | `_join_session()` | `main_window.py` |
| File → Disconnect | `_disconnect_session()` | |
| File → Save/Load Session | `_save_session()` / `_load_session()` | |

Intentional host shutdown is one path for all stop moments (pre-invite, mid-ICE gather, post-`invite_ready`, live guest):

1. `stop_session` sets `_shutting_down` and schedules async `_close` via `run_coroutine_threadsafe` (no `fut.result(timeout=2.0)` barrier).
2. `_close` cancels invite/ICE tasks (`gather(..., return_exceptions=True)`), closes peer connections, then **`loop.stop()`** — the only intentional stop site during shutdown.
3. `run()` always proceeds to `run_forever` after the initial invite `run_until_complete` (catching `CancelledError`) unless `_close` already finished during that call; mid-invite cancel must not skip the loop while `_close` still needs to run.
4. After the QThread joins, **`stop_session` owns `loop.close()`**. `run()`’s `finally` must not close the loop during shutdown (that raced the close Future → 2 s hang + `Task was destroyed`).
5. `_disconnect_session` clears `_session_role`, **disconnects host/guest Qt signals before `stop_session`**, then shows **`Disconnected` last**. Handlers (`guest_disconnected`, ICE, invite, slot errors) no-op when `role is None`, so queued late signals cannot overwrite the final status.

While `_shutting_down`, `run()` does **not** emit `connection_failed`. Mid-session failures whose text happens to contain `Event loop is closed` / `Future completed` still emit Connection Failed.

Dialogs: `gui/dialogs/session_dialog.py` — `HostSessionDialog` (slot list + New Invite), `JoinSessionDialog`.

Guest mode: combat/character/session save-load/Combat Zone simulate disabled; `_notify_game_state_changed()` no-op on guest. The host-confirmed guest `player_id` is shown persistently in the status-bar permanent `Player: ...` widget across syncs.

## Host Connect Flow (Discord)

1. Host: File → Host Session → copy **invite** for a slot (New Invite for additional guests).
2. Guest: File → Join Session → paste invite → Connect → copy **answer**.
3. Host: select slot, paste answer → Connect Guest.
4. ICE + STUN (`stun.l.google.com:19302`) → data channel open → guest sends `player_hello` + `request_state` → host sends `full_state`.

### Reconnect (guest drop without host Disconnect)

- While `_session_role == "host"` and `_p2p_host` is alive, File → Host Session **reopens** the existing `HostSessionDialog` (no new `P2PSessionHost`).
- `PeerSlot.answered` is set after a successful answer `setRemoteDescription`. Unused offers (`invite_code`, not answered, channel `None`/`connecting`) may be re-emitted; **closed/failed** slots are purged and must not reuse a dead offer.
- On `guest_disconnected`, host discards the network slot and removes the `HostSessionDialog` row (`remove_slot`), status-bar notify only (no shared Combat Log entry), and ICE `closed`/`failed` must not overwrite that notice. New invites also prune stale `disconnected` rows.

### Guest identity and join errors (BUG-23, BUG-24, BUG-2026-11-19-02/03)

- Guest persists one random `client_id` per profile (QSettings `session/guest_client_id`), and `player_id = player_id_for_client_id(client_id)` in `session/guest_identity.py`. Display name is *not* an identity key. Deleting the saved client id makes the next Join a new player; old token `controlled_by` stays on the host for manual reassignment via Token Properties.

The host registry is host-runtime only and host-persisted: `SessionMeta.guest_identities` maps `client_id -> player_id` in memory and is stored in host QSettings (`session/host_guest_identities`), never serialized by `SessionMeta.to_dict()` — so neither full-state sync nor Save Session files expose guest bearer ids. `SessionMeta.from_dict()` ignores a legacy `guest_identities` key in old saves, so old session files cannot resurrect them. After a successful hello the host binds `slot_id -> player_id`; `player_intent` handling ignores the payload `player_id` and uses the slot-bound player, NACKing any mismatch to the source slot via `send_message_to_slot(slot_id)`. A hello without a valid `client_id` is rejected unless `PC_QA_AUTO_HELLO=1`; claiming `player_id == "host"` is always rejected.

Legacy migration is one-time and guarded:
- the guest sends `legacy_player_id` only while a pending legacy entry exists in QSettings;
- migration evidence is the host-local `_saved_offline_players` list: Load Session **replaces** it with non-host players from that file (before `apply_live_host_roster`; a save with no guests clears it), and Host Session start **replaces** it with the current window’s non-host players before wiping live roster to `[host]`. It is never merged across loads. The live connected roster is **not** the evidence source — Host Session resets it, so using `meta.get_player` alone made real Load/Host migration impossible;
- the host accepts a legacy claim only if it is an old-format `guest-1..999` / `guest-<8hex>` id, is not the current derived `guest-<12hex>` format, is not already bound in the registry, is not live in another slot, and matches the same **normalized** display name on the offline/saved PlayerInfo for that id;
- normalized display-name lookup is `normalize_display_name()`: trim, casefold, and collapse whitespace; a free old id by itself is never enough for a fresh device to claim it;
- known `client_id` mappings are authoritative, even if the guest claims the derived id after migration;
- the host sends `HELLO_ACK(player_id, client_id)` to the source slot immediately after registry resolution and before final publish; the guest adopts the assigned id into `_player_id` / `session/guest_player_id`, but removes the pending `session/guest_player_ids` legacy entry **only when** `ack.player_id == pending_legacy` (a derived-id ack must leave the claim for a later retry);
- the registry is persisted only after a successful hello, so an aborted Join does not burn the migration.
- `P2PSessionGuest.connect_with_invite` keeps the `Future` and emits `connection_failed` on exception. Invite decode errors are user-friendly (no raw zlib/binascii text), the offer SDP must look like `v=0` + `m=` lines, and the answer → host-connect wait has a 60 s `QTimer` timeout in `MainWindow` (`HOST_CONNECT_TIMEOUT_MS`). The timeout stops only on data channel open — ICE `connected` alone does not prove the game channel works.
- Host answer errors are non-fatal: `P2PSessionHost.slot_error` reports an invalid invite/answer, damaged code, or bad SDP and `MainWindow` reports it in the Host Session dialog without disconnecting the host session. Answer timers are per-slot (60 s); a timeout is slot-scoped, prints `answer timeout — create a new invite`, marks and closes/discards the PC, and is deliberately **time-boxed** (10 s) rather than permanent. A real `guest_disconnected` clears that timeout text immediately and S17 disconnect text takes precedence over ICE `closed`/`failed`.
- `slot_ids_for_player()` ignores closed slots, so a killed guest process no longer makes the same guest look already-connected on reconnect. Rejected slots keep their `rejected: <reason>` dialog row instead of being overwritten by generic disconnect handling.
- Malformed guest messages are dropped: non-dict `payload` and non-dict `args` never reach the hello/intent handlers. A `player_intent` with non-string `player_id`, `intent_id`, `token_id`, or `action` (or a non-dict `args`/preview payload) returns a slot-scoped `intent_nack` instead of raising `TypeError`; `P2PSessionHost._wire_channel` mirrors the scalar shape check before forwarding for defense in depth.
- Spend a slot on any answer attempt: `slot.answer_attempted` prevents the same offer from being re-emitted after a failed answer. Invite creation is serialized, emits as soon as `setLocalDescription` completes, and always mints a new offer after a spent slot rather than re-emitting an unused slot from before the answer attempt.

### Save Session errors (BUG-22, BUG-2026-11-19-01)

- `session/persistence.session_path_error` validates the path (empty, NUL, overlong name, folder, missing dir, not writable) and never raises; `SaveLoadSessionDialog` checks it before accept and catches validator exceptions; OK/Cancel are `autoDefault=False`.
- `MainWindow._save_session` catches `Exception` and shows `QMessageBox.critical` instead of aborting the process.
- Host guest-disconnect hints are host-local only (status bar / Host Session dialog); they are never appended to the shared Combat Log.

## Serialization Rules

1. `Character.add_gear()` uses `copy.deepcopy` — DB templates must not mutate.
2. Gear JSON: `gear_ref` (item name) + optional `armor_delta` (layer conditions).
3. Unknown gear name: inline `Armor` rebuild from `armor_delta`; other types become a stub `Gear` (sync must not abort).
4. Enums serialized as `.name` strings.

## Dependencies

```
aiortc>=1.9.0
websockets>=12.0
zeroconf>=0.131.0
```

See [`requirements.txt`](../requirements.txt).

## Tests

```bash
pytest tests/session/
```

| File | Focus |
|------|-------|
| `test_serialization.py` | Character/gear round-trip, armor degradation, GameState JSON |
| `test_sync_protocol.py` | `domain_delta`, stale revision ignore |
| `test_transport_chunking.py` | base64 chunks, packet size &lt; 64 KiB |
| `test_publisher.py` | QTimer debounce, single `publish_now` bump |
| `test_p2p_host_slots.py` | PeerSlot routing, inbound HELLO/INTENT |
| `test_p2p_guest_bootstrap.py` | Answerer already-open, send queue |
| `test_webrtc_loopback.py` | In-process aiortc uplink (no STUN) |
| `test_guest_move_intent.py` | Pending move / continue / ownership |
| `test_qa_auto_hello.py` | `PC_QA_AUTO_HELLO` default off |
| `test_bridge.py` | capture/apply symmetry, `tokens=None` clear |
| `test_revision_and_gear.py` | revision-0 guard, unknown gear stub |

## Agent Tips

1. **Do not** put combat resolution on the network layer — host runs `CombatSimulator`, syncs results.
2. Extend `GameState` domains, not ad-hoc parallel state in `MainWindow`.
3. New UI fields to sync: hook `MainWindow._notify_game_state_changed()` and extend `GameStateBridge`.
4. `aiortc` requires `RTCConfiguration` object — use `create_peer_connection()`, not a dict.
5. aiortc callbacks → Qt signal → GUI thread only; never call `capture_from_window` / widget APIs from the worker.
6. Multi-guest: one invite/answer pair per `PeerSlot`; never reuse a completed/closed offer for a second guest or reconnect.
7. Guest answerer: always handle already-open datachannel; pre-register hello credentials before `connect_with_invite`.
8. Guest reconnect: reopen Host Session dialog → New Invite (fresh PC) → guest rejoins; host need not Disconnect.
