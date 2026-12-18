"""BUG-2026-12-18-02: guest applies host impulse_combat from full_state."""

from __future__ import annotations

from copy import deepcopy

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.game_state import GameState
from phoenix_command.session.serialization import character_to_dict
from tests.gui.test_chunk6_hotkeys import _find


def _armed(name: str, weapon: Weapon) -> Character:
    char = Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    char.add_gear(weapon)
    return char


def _map_state() -> MapState:
    return MapState(layers=[MapLayer(id="ground", name="G")], active_layer_id="ground")


def _tokens(*, guest_owns: bool = True) -> TokenState:
    tokens = TokenState()
    tokens.placements["t1"] = TokenPlacement(
        token_id="t1",
        q=0,
        r=0,
        facing=0,
        character_name="F",
        layer_id="ground",
        side_id="alpha",
        controlled_by="guest-1" if guest_owns else "host",
    )
    tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        q=2,
        r=0,
        facing=6,
        character_name="E",
        layer_id="ground",
        side_id="bravo",
        controlled_by="host",
    )
    return tokens


def _ic(
    *,
    map_mode: str = "combat",
    phase: int = 1,
    impulse: int = 0,
    ac: float = 8.0,
    fire_mode: str = "single",
    pending: str | None = None,
    shot_preview: PendingShotPreview | None = None,
    held: str | None = None,
) -> ImpulseCombatState:
    ic = ImpulseCombatState(map_mode=map_mode, phase=phase, impulse=impulse)
    ic.sides = {"alpha": "Alpha", "bravo": "Bravo"}
    for tid, mode in (("t1", fire_mode), ("t2", "single")):
        rt = TokenCombatRuntime(
            ac_remaining=ac,
            held_weapon_name=held,
            weapon_ready=WeaponReady.SHOULDERED.value if held else None,
            fire_mode=mode,
        )
        if pending and tid == "t1":
            rt.pending_action_id = pending
            rt.pending_progress_ac = 1.0
            rt.pending_total_cost_ac = 2.0
            rt.move_target_q = 1
            rt.move_target_r = 0
        ic.token_runtime[tid] = rt
    ic.shot_preview = shot_preview
    return ic


def _preview(*, proposed_by: str = "guest-1") -> PendingShotPreview:
    m4 = _find("M4A1")
    ammo = m4.ammunition_types[0].name if m4.ammunition_types else ""
    return PendingShotPreview(
        preview_id="p-guest",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by=proposed_by,
        status="open",
        fire_mode="single",
        weapon_name=m4.name,
        ammo_name=ammo,
        fire_kind="single",
        target_token_ids=["t2"],
    )


def _chars(weapon: Weapon) -> dict[str, Character]:
    return {"F": _armed("F", weapon), "E": _armed("E", weapon)}


def _seed_window(
    win: MainWindow,
    *,
    role: str | None,
    player_id: str,
    guest_owns: bool = True,
    ic: ImpulseCombatState | None = None,
) -> None:
    m4 = _find("M4A1")
    win._merge_map_characters(_chars(m4))
    win.hex_map_view.set_map_state(_map_state())
    win.hex_map_view.set_token_state(_tokens(guest_owns=guest_owns))
    held = m4.name
    win.hex_map_view.set_impulse_combat_state(ic or _ic(held=held), rebuild=False)
    win._game_bridge.capture_from_window(win)
    win._session_role = role
    win._player_id = player_id
    if role == "guest":
        win._set_guest_mode(True)
        win.hex_map_view.set_session_context("guest", player_id, [])
    elif role == "host":
        win._set_guest_mode(False)
        win.hex_map_view.set_session_context("host", player_id, [])
    win.hex_map_view._selected_token_id = "t1"
    win.hex_map_view._impulse_combat.selected_token_id = "t1"


def _remote(
    *,
    ic: ImpulseCombatState,
    guest_owns: bool = True,
    revision: int = 3,
) -> GameState:
    m4 = _find("M4A1")
    chars = _chars(m4)
    state = GameState(revision=revision)
    state.combat.characters = [character_to_dict(c) for c in chars.values()]
    state.map = _map_state()
    state.tokens = _tokens(guest_owns=guest_owns)
    state.impulse_combat = ic
    return state


def _view_ic(win: MainWindow) -> ImpulseCombatState:
    return win.hex_map_view.get_impulse_combat_state()


def _clone_ic(ic: ImpulseCombatState) -> ImpulseCombatState:
    return ImpulseCombatState.from_dict(ic.to_dict())


def _diverge_view_from_bridge(win: MainWindow) -> ImpulseCombatState:
    """Put a distinct live IC on the view so a stale bridge stamp is observable."""
    live = _clone_ic(win.hex_map_view.get_impulse_combat_state())
    live.phase = max(2, live.phase)
    win.hex_map_view.set_impulse_combat_state(live, rebuild=False)
    stale = _clone_ic(live)
    stale.phase = 1
    stale.token_runtime["t1"].ac_remaining = 0.25
    stale.shot_preview = None
    win._game_bridge.state.impulse_combat = stale
    win._game_bridge.state.tokens = deepcopy(win.hex_map_view.get_token_state())
    return live


def _close(win: MainWindow) -> None:
    if win._shot_preview_dialog is not None:
        win._shot_preview_dialog.close()
        win._shot_preview_dialog = None
    win.close()


def test_guest_apply_updates_impulse_ac_pending_fire_mode_and_preview(qapp) -> None:
    guest = MainWindow()
    _seed_window(
        guest,
        role="guest",
        player_id="guest-1",
        ic=_ic(map_mode="edit", ac=8.0, held=_find("M4A1").name),
    )
    preview = _preview()
    incoming_ic = _ic(
        map_mode="combat",
        phase=2,
        impulse=2,
        ac=1.0,
        fire_mode="auto",
        pending="move",
        shot_preview=preview,
        held=_find("M4A1").name,
    )
    remote = _remote(ic=incoming_ic)
    guest._game_bridge.apply_remote_state(remote, guest)

    view = _view_ic(guest)
    assert view.map_mode == "combat"
    assert view.phase == 2
    assert view.impulse == 2
    rt = view.token_runtime["t1"]
    assert rt.ac_remaining == 1.0
    assert rt.fire_mode == "auto"
    assert rt.pending_action_id == "move"
    assert view.shot_preview is not None
    assert view.shot_preview.preview_id == "p-guest"
    assert guest._game_bridge.state.impulse_combat.token_runtime["t1"].ac_remaining == 1.0
    assert not guest.hex_map_view._combat_bar.isHidden()
    _close(guest)


def test_guest_apply_without_owned_tokens_still_applies_ic(qapp) -> None:
    guest = MainWindow()
    _seed_window(
        guest,
        role="guest",
        player_id="guest-1",
        guest_owns=False,
        ic=_ic(map_mode="edit", ac=8.0, held=_find("M4A1").name),
    )
    remote = _remote(
        ic=_ic(phase=3, impulse=1, ac=2.0, held=_find("M4A1").name),
        guest_owns=False,
    )
    guest._game_bridge.apply_remote_state(remote, guest)
    view = _view_ic(guest)
    assert view.phase == 3
    assert view.impulse == 1
    assert view.token_runtime["t1"].ac_remaining == 2.0
    _close(guest)


def test_guest_first_and_second_snapshot_apply_ic(qapp) -> None:
    guest = MainWindow()
    guest._session_role = "guest"
    guest._player_id = "guest-1"
    guest._set_guest_mode(True)

    first = _remote(ic=_ic(phase=1, impulse=0, ac=6.0, held=_find("M4A1").name), revision=1)
    guest._game_bridge.apply_remote_state(first, guest)
    assert _view_ic(guest).token_runtime["t1"].ac_remaining == 6.0
    assert _view_ic(guest).map_mode == "combat"

    second = _remote(
        ic=_ic(phase=2, impulse=3, ac=1.5, fire_mode="3rb", held=_find("M4A1").name),
        revision=2,
    )
    guest._game_bridge.apply_remote_state(second, guest)
    view = _view_ic(guest)
    assert view.phase == 2
    assert view.impulse == 3
    assert view.token_runtime["t1"].ac_remaining == 1.5
    assert view.token_runtime["t1"].fire_mode == "3rb"
    _close(guest)


def test_combat_engine_during_apply_does_not_overwrite_incoming_ic(qapp) -> None:
    guest = MainWindow()
    _seed_window(
        guest,
        role="guest",
        player_id="guest-1",
        ic=_ic(ac=8.0, held=_find("M4A1").name),
    )
    incoming_ic = _ic(phase=2, impulse=2, ac=1.0, held=_find("M4A1").name)
    remote = _remote(ic=incoming_ic)
    incoming_obj = remote.impulse_combat
    seen: list[tuple[bool, float]] = []
    orig = guest._combat_engine

    def _spy():
        engine = orig()
        ic = guest._game_bridge.state.impulse_combat
        seen.append((ic is incoming_obj, ic.token_runtime["t1"].ac_remaining))
        return engine

    guest._combat_engine = _spy  # type: ignore[method-assign]
    guest._game_bridge.apply_remote_state(remote, guest)
    assert seen, "guest combat bar providers should call _combat_engine during apply"
    for is_incoming, ac in seen:
        assert is_incoming
        assert ac == 1.0
    _close(guest)


def test_guest_preview_dialog_opens_host_has_no_modal(qapp) -> None:
    guest = MainWindow()
    _seed_window(
        guest,
        role="guest",
        player_id="guest-1",
        ic=_ic(ac=6.0, held=_find("M4A1").name),
    )
    remote = _remote(
        ic=_ic(ac=6.0, shot_preview=_preview(), held=_find("M4A1").name)
    )
    guest._game_bridge.apply_remote_state(remote, guest)
    guest._maybe_show_shot_preview()
    assert guest._shot_preview_dialog is not None
    assert guest._shot_preview_dialog.isVisible()

    host = MainWindow()
    _seed_window(host, role="host", player_id="host", ic=_ic(ac=6.0, held=_find("M4A1").name))
    ok, msg = host._host_open_shot_preview("t1", "guest-1")
    assert ok, msg
    assert host._shot_preview_dialog is None
    _close(guest)
    _close(host)


def test_guest_keeps_local_token_selection_across_apply(qapp) -> None:
    guest = MainWindow()
    _seed_window(
        guest,
        role="guest",
        player_id="guest-1",
        ic=_ic(ac=6.0, held=_find("M4A1").name),
    )
    guest.hex_map_view._selected_token_id = "t1"
    incoming = _ic(phase=2, impulse=1, ac=2.0, held=_find("M4A1").name)
    incoming.selected_token_id = "t2"
    guest._game_bridge.apply_remote_state(_remote(ic=incoming), guest)
    assert guest.hex_map_view.get_selected_token_id() == "t1"
    assert _view_ic(guest).phase == 2
    _close(guest)


def test_solo_enter_combat_refills_ac_and_move_spends_ac(qapp) -> None:
    win = MainWindow()
    _seed_window(
        win,
        role=None,
        player_id="host",
        ic=_ic(map_mode="edit", ac=0.0, held=_find("M4A1").name),
    )
    win._on_map_mode_changed("combat")
    view = _view_ic(win)
    assert view.map_mode == "combat"
    assert view.token_runtime["t1"].ac_remaining > 0.0
    before = view.token_runtime["t1"].ac_remaining
    result = win._apply_combat_action(
        "t1", "move", {"target_q": 1, "target_r": 0}, "host", True
    )
    assert result.success, result.message
    after = _view_ic(win).token_runtime["t1"].ac_remaining
    assert after < before
    _close(win)


def test_host_confirm_cancel_and_queued_fire_use_live_view_ic(qapp) -> None:
    host = MainWindow()
    _seed_window(host, role="host", player_id="host", ic=_ic(ac=6.0, held=_find("M4A1").name))
    host._game_bridge.state.meta.house_rules["hr.friendly_fire"] = "off"

    ok, msg = host._host_open_shot_preview("t1", "host")
    assert ok, msg
    live = _diverge_view_from_bridge(host)
    assert live.shot_preview is not None
    host._on_preview_cancelled("p-unused")
    assert _view_ic(host).shot_preview is None
    assert host._game_bridge.state.impulse_combat.shot_preview is None
    assert _view_ic(host).phase == live.phase

    ok, msg = host._host_open_shot_preview("t1", "host")
    assert ok, msg
    live = _diverge_view_from_bridge(host)
    preview = live.shot_preview
    assert preview is not None
    ac_before = _view_ic(host).token_runtime["t1"].ac_remaining
    confirmed, cmsg, _code = host._host_confirm_shot("host", {})
    assert confirmed, cmsg
    view = _view_ic(host)
    assert view.shot_preview is None
    assert view.token_runtime["t1"].ac_remaining < ac_before
    assert view.phase == live.phase
    assert view.pending_impulse_fires

    live = _diverge_view_from_bridge(host)
    live_impulse, live_phase = live.impulse, live.phase
    host._on_advance_impulse()
    view = _view_ic(host)
    assert view.pending_impulse_fires == []
    assert view.impulse != live_impulse or view.phase != live_phase
    _close(host)


def test_resolve_pending_impulse_fire_syncs_live_view_ic(qapp) -> None:
    host = MainWindow()
    _seed_window(host, role="host", player_id="host", ic=_ic(ac=6.0, held=_find("M4A1").name))
    host._game_bridge.state.meta.house_rules["hr.friendly_fire"] = "off"
    ok, msg = host._host_open_shot_preview("t1", "host")
    assert ok, msg
    confirmed, cmsg, _code = host._host_confirm_shot("host", {})
    assert confirmed, cmsg
    assert _view_ic(host).pending_impulse_fires
    live = _diverge_view_from_bridge(host)
    pf = live.pending_impulse_fires[0]
    host._resolve_pending_impulse_fire(pf, interactive=False)
    view = _view_ic(host)
    # Resolve must mutate the live view IC (last-shot hex), not a stale bridge copy.
    assert view.phase == live.phase
    assert view.token_runtime["t1"].last_shot_q is not None
    log_txt = " ".join(
        e.message if hasattr(e, "message") else str(e)
        for e in host.combat_log.get_log_entries()
    )
    assert "Fire cancelled" not in log_txt
    _close(host)


def test_host_apply_combat_action_keeps_view_and_bridge_in_sync(qapp) -> None:
    host = MainWindow()
    _seed_window(host, role="host", player_id="host", ic=_ic(ac=6.0, held=_find("M4A1").name))
    _diverge_view_from_bridge(host)
    result = host._apply_combat_action(
        "t1", "move", {"target_q": 1, "target_r": 0}, "host", True
    )
    assert result.success, result.message
    view_ic = _view_ic(host)
    view_tok = host.hex_map_view.get_token_state()
    bridge_ic = host._game_bridge.state.impulse_combat
    bridge_tok = host._game_bridge.state.tokens
    assert view_ic is bridge_ic
    assert view_tok is bridge_tok
    assert view_ic.token_runtime["t1"].ac_remaining == bridge_ic.token_runtime["t1"].ac_remaining
    assert view_tok.placements["t1"].q == 1
    assert bridge_tok.placements["t1"].q == 1
    _close(host)
