"""Table 7B catalog completion side effects (detailed path)."""

from __future__ import annotations

from typing import Callable

from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import MapLayer, MapState, Opening
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import axial_neighbors, wall_on_edge

DRAW_ACTIONS = frozenset(
    {
        "draw_shoulder_holster",
        "draw_belt_holster",
        "draw_police_holster",
        "draw_old_west_holster",
        "draw_modern_holster",
        "grab_slung_weapon",
        "pick_up_weapon",
    }
)

RELOAD_MICRO = frozenset(
    {
        "cock_revolver_pistol",
        "take_bullet_magazine",
        "replace_bullet_magazine",
        "link_belt_ammo",
        "load_round_magazine",
        "load_charging_strip",
        "open_hinged_ammo_can",
        "open_paper_ammo_box",
        "unload_weapon",
    }
)

WINDOW_ACTIONS = frozenset(
    {
        "open_window_two_hands",
        "break_clear_glass",
        "climb_through_window",
        "get_out_trench",
    }
)


def first_pistol_name(char: Character | None) -> str | None:
    if not char:
        return None
    from phoenix_command.models.enums import WeaponType

    pistolish = {WeaponType.AUTOMATIC_PISTOL}
    for name in ("PISTOL", "REVOLVER", "MACHINE_PISTOL", "SUBMACHINE_GUN"):
        if hasattr(WeaponType, name):
            pistolish.add(getattr(WeaponType, name))
    for item in char.equipment:
        if isinstance(item, Weapon) and item.weapon_type in pistolish:
            return item.name
    for item in char.equipment:
        if isinstance(item, Weapon):
            return item.name
    return None


def apply_reload_micro(rt: TokenCombatRuntime, action_id: str) -> None:
    if action_id == "take_bullet_magazine":
        rt.mag_in_hand = True
    elif action_id == "replace_bullet_magazine":
        if rt.mag_in_hand:
            rt.weapon_cycled = True
            rt.mag_in_hand = False
    elif action_id in ("link_belt_ammo", "load_round_magazine", "load_charging_strip"):
        rt.weapon_cycled = True
        rt.mag_in_hand = False
    elif action_id in ("open_hinged_ammo_can", "open_paper_ammo_box"):
        rt.ammo_can_open = True
    elif action_id == "cock_revolver_pistol":
        rt.weapon_cycled = True
    elif action_id == "unload_weapon":
        rt.weapon_cycled = False
        rt.mag_in_hand = True


def _weapon_by_name(char: Character | None, name: str | None) -> Weapon | None:
    if not char or not name:
        return None
    for item in char.equipment:
        if isinstance(item, Weapon) and item.name == name:
            return item
    return None


def apply_draw(
    rt: TokenCombatRuntime,
    char: Character | None,
    action_id: str,
    weapon_name: str | None = None,
) -> None:
    name = weapon_name or first_pistol_name(char)
    if name:
        rt.held_weapon_name = name
    rt.firing_stance_held = False
    rt.looking_over_cover = False
    if action_id == "pick_up_weapon" and not name and char:
        for item in char.equipment:
            if isinstance(item, Weapon):
                rt.held_weapon_name = item.name
                break
    from phoenix_command.geometry.weapon_ready import WeaponReady, is_pistol_class
    from phoenix_command.simulations.firing_stance import on_weapon_ready_changed

    held = _weapon_by_name(char, rt.held_weapon_name)
    holster_draw = action_id.startswith("draw_") and action_id.endswith("_holster")
    if holster_draw or is_pistol_class(held):
        on_weapon_ready_changed(rt, WeaponReady.PISTOL_COMPRESSED)
    else:
        on_weapon_ready_changed(rt, WeaponReady.COMPRESSED)


def find_adjacent_opening(
    layer: MapLayer | None,
    placement: TokenPlacement,
    kind: str,
    *,
    orientation: str = "flat",
    allow_open_window: bool = False,
) -> tuple[str, Opening, int, int, int] | None:
    """Return (wall_key, opening, nq, nr, edge) for adjacent opening of kind."""
    if not layer:
        return None
    for nq, nr, edge in axial_neighbors(placement.q, placement.r, orientation):
        found = wall_on_edge(layer, placement.q, placement.r, edge, orientation)
        if not found:
            continue
        key, wall = found
        for opening in wall.openings:
            if opening.kind != kind:
                continue
            if kind == "window":
                if opening.state == "open" and not allow_open_window:
                    continue
                if opening.state not in ("closed", "locked", "broken", "open"):
                    continue
            if kind == "door" and opening.state not in ("closed", "locked"):
                continue
            return key, opening, nq, nr, edge
    return None


def window_action_available(
    layer: MapLayer | None,
    placement: TokenPlacement,
    *,
    orientation: str = "flat",
    map_state: MapState | None = None,
) -> bool:
    from phoenix_command.simulations.map_doors import find_geo_window

    if find_geo_window(layer, placement, map_state) is not None:
        return True
    return (
        find_adjacent_opening(
            layer,
            placement,
            "window",
            orientation=orientation,
            allow_open_window=True,
        )
        is not None
    )


def precheck_window_action(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    action_id: str,
    layer: MapLayer | None,
    *,
    orientation: str = "flat",
    map_state: MapState | None = None,
    tokens: dict | None = None,
    runtimes: dict | None = None,
    rules: dict | None = None,
) -> tuple[bool, str, str]:
    """Return (ok, message, reason_code). Refuse climb before AC."""
    if action_id == "get_out_trench":
        return True, "", ""
    from phoenix_command.geometry.placement import (
        body_footprint_on,
        hex_capacity_geometric,
        why_not_stand,
    )
    from phoenix_command.gui.utils.hex_geometry import is_in_bounds
    from phoenix_command.simulations.map_doors import find_geo_window, geo_climb_landing

    geo = find_geo_window(layer, placement, map_state)
    allow_open = action_id == "climb_through_window"
    hex_found = find_adjacent_opening(
        layer,
        placement,
        "window",
        orientation=orientation,
        allow_open_window=allow_open,
    )
    if geo is None and not hex_found:
        return False, "No adjacent window", "no_window"

    dest_q = dest_r = None
    dest_ox = dest_oy = 0.0
    if action_id == "climb_through_window":
        grid = map_state.grid if map_state is not None else None
        if geo is not None and map_state is not None:
            landed = geo_climb_landing(geo.wall, geo.opening, map_state, placement)
            if landed is None:
                return False, "Window leads out of bounds", "out_of_bounds"
            dest_q, dest_r, dest_ox, dest_oy = landed
        elif hex_found is not None:
            _key, _opening, nq, nr, _edge = hex_found
            dest_q, dest_r = int(nq), int(nr)
            if grid is not None and not is_in_bounds(dest_q, dest_r, grid):
                return False, "Window leads out of bounds", "out_of_bounds"
        if dest_q is not None and layer is not None:
            key = f"{dest_q},{dest_r}"
            obst = (layer.obstacles or {}).get(key)
            if obst is not None and bool(getattr(obst, "blocks_movement", True)):
                return False, "Landing hex blocked by obstacle", "blocked_by_wall"
        if dest_q is not None and map_state is not None:
            check_occ = body_footprint_on(rules) or hex_capacity_geometric(rules)
            if check_occ:
                probe = TokenPlacement(
                    token_id=placement.token_id,
                    character_name=placement.character_name,
                    layer_id=placement.layer_id,
                    q=int(dest_q),
                    r=int(dest_r),
                    facing=int(placement.facing),
                    offset_x=float(dest_ox),
                    offset_y=float(dest_oy),
                )
                stand = why_not_stand(
                    probe,
                    map_state,
                    stance=str(rt.stance or "standing"),
                    tokens=tokens,
                    runtimes=runtimes,
                    rules=rules,
                )
                if not stand.ok:
                    return (
                        False,
                        stand.message or "Landing occupied",
                        stand.reason_code or "no_room_in_hex",
                    )
    return True, "", ""


def apply_window_or_trench(
    placement: TokenPlacement,
    rt: TokenCombatRuntime,
    action_id: str,
    layer: MapLayer | None,
    terrain_is_trench: Callable[[int, int], bool] | None = None,
    *,
    orientation: str = "flat",
    grid=None,
    map_state: MapState | None = None,
) -> str:
    if action_id == "get_out_trench":
        # Move to first adjacent non-trench hex if possible
        if terrain_is_trench and terrain_is_trench(placement.q, placement.r):
            for nq, nr, _ in axial_neighbors(placement.q, placement.r, orientation):
                if grid is not None:
                    from phoenix_command.gui.utils.hex_geometry import is_in_bounds

                    if not is_in_bounds(nq, nr, grid):
                        continue
                if not terrain_is_trench(nq, nr):
                    placement.q, placement.r = nq, nr
                    return f"Climbed out of trench to ({nq},{nr})"
        return "Left trench (no adjacent clear hex)"

    allow_open = action_id == "climb_through_window"
    from phoenix_command.simulations.map_doors import find_geo_window, geo_climb_landing

    geo = find_geo_window(layer, placement, map_state)
    found = find_adjacent_opening(
        layer,
        placement,
        "window",
        orientation=orientation,
        allow_open_window=allow_open,
    )
    if geo is None and not found:
        return "No adjacent window"
    if geo is not None:
        opening = geo.opening
        if action_id == "open_window_two_hands":
            opening.state = "open"
            return "Window opened"
        if action_id == "break_clear_glass":
            opening.state = "open"
            return "Glass broken and cleared"
        if action_id == "climb_through_window":
            if map_state is None:
                return "No adjacent window"
            landed = geo_climb_landing(geo.wall, opening, map_state, placement)
            if landed is None:
                return "Window leads out of bounds"
            nq, nr, ox, oy = landed
            if opening.state not in ("open", "broken"):
                opening.state = "open"
            placement.q, placement.r = nq, nr
            placement.offset_x = ox
            placement.offset_y = oy
            return f"Climbed through window to ({nq},{nr})"
        return action_id
    assert found is not None
    _key, opening, nq, nr, _edge = found
    if action_id == "open_window_two_hands":
        opening.state = "open"
        return "Window opened"
    if action_id == "break_clear_glass":
        opening.state = "open"
        return "Glass broken and cleared"
    if action_id == "climb_through_window":
        if grid is not None:
            from phoenix_command.gui.utils.hex_geometry import is_in_bounds

            if not is_in_bounds(nq, nr, grid):
                return "Window leads out of bounds"
        if opening.state not in ("open", "broken"):
            opening.state = "open"
        placement.q, placement.r = nq, nr
        return f"Climbed through window to ({nq},{nr})"
    return action_id
