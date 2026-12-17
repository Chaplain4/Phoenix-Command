"""BUG-2026-12-17-01: free facing on hex enter must leave a valid body pose."""

from __future__ import annotations

import math

import pytest

from phoenix_command.geometry.placement import why_not_rotate, why_not_stand
from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.session.domains.map_state import GeoMaterialRef, GeoWall
from phoenix_command.simulations import map_route
from phoenix_command.simulations.hex_frame import (
    apply_free_facing,
    axial_neighbors,
    direction_index_to_facing,
    neighbor_direction_index,
)
from tests.geometry.builders import default_grid, layer_with_geometry
from tests.simulations.test_chunk8_move_capacity import _engine

RULES = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}


def _stand(engine, tok):
    rt = engine.get_runtime(tok.token_id)
    return why_not_stand(
        tok,
        engine.map_state,
        stance=rt.stance,
        tokens=engine.tokens.placements,
        runtimes=engine.impulse_combat.token_runtime,
        rules=engine._house_rules(),
        revision=map_route.passability_revision(),
    )


def _finish_move(engine, tok, nq: int, nr: int):
    result = engine.apply_action("t1", "move", {"target_q": nq, "target_r": nr})
    for _ in range(8):
        if (tok.q, tok.r) == (nq, nr) or not result.success:
            break
        engine.refill_impulse_ac()
        result = engine.apply_action("t1", "move", {"target_q": nq, "target_r": nr})
    return result


def _neighbor_needing_free(facing: int, steps: int) -> tuple[int, int, int]:
    for nq, nr, _edge in axial_neighbors(2, 2, "flat"):
        di = neighbor_direction_index(2, 2, nq, nr, "flat")
        des = direction_index_to_facing(di, "flat")
        if apply_free_facing(facing, des, free_steps=2) == (facing + steps) % 12:
            return nq, nr, des
    raise AssertionError(f"no neighbour needs free steps={steps} from facing {facing}")


def _bend_layer(nq: int, nr: int):
    grid = default_grid()
    mpp = meters_per_px(grid)
    sx, sy = axial_to_pixel(2, 2, grid)
    dx, dy = axial_to_pixel(nq, nr, grid)
    ux, uy = dx - sx, dy - sy
    length = math.hypot(ux, uy)
    ux, uy = ux / length, uy / length
    px, py = -uy, ux
    width = 0.5 / mpp
    a0, a1 = -0.3 / mpp, 3.0 / mpp

    def seg(sign: float, wid: str) -> GeoWall:
        return GeoWall(
            id=wid,
            points=[
                (dx + ux * a0 + sign * px * width, dy + uy * a0 + sign * py * width),
                (dx + ux * a1 + sign * px * width, dy + uy * a1 + sign * py * width),
            ],
            mat=GeoMaterialRef(),
        )

    return layer_with_geometry(walls={"dl": seg(1, "dl"), "dr": seg(-1, "dr")}), grid


def _nub_layer(nq: int, nr: int):
    grid = default_grid()
    mpp = meters_per_px(grid)
    cx, cy = axial_to_pixel(nq, nr, grid)
    wall = GeoWall(
        id="nub",
        points=[(cx + 0.8 / mpp, cy - 0.12 / mpp), (cx + 0.8 / mpp, cy + 0.12 / mpp)],
        mat=GeoMaterialRef(),
    )
    return layer_with_geometry(walls={"nub": wall}), grid


def test_bend_prone_ends_valid_or_nacks_without_spend() -> None:
    # Start two steps off the corridor axis so the free turn is required.
    nq, nr, f0 = None, None, 0
    for cand_q, cand_r, _edge in axial_neighbors(2, 2, "flat"):
        di = neighbor_direction_index(2, 2, cand_q, cand_r, "flat")
        cand_des = direction_index_to_facing(di, "flat")
        start = (cand_des - 2) % 12
        if apply_free_facing(start, cand_des, free_steps=2) == cand_des:
            nq, nr, _des, f0 = cand_q, cand_r, cand_des, start
            break
    assert nq is not None
    layer, grid = _bend_layer(nq, nr)
    engine, tok = _engine(ac=8.0, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    tok.facing = f0
    ac = engine.get_runtime("t1").ac_remaining
    q0, r0, face0 = tok.q, tok.r, tok.facing
    result = _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert result.success
        assert _stand(engine, tok).ok, (tok.facing, _stand(engine, tok))
    else:
        assert result.success is False
        assert result.reason_code in ("body_rotate_blocked", "body_blocked", "blocked_by_wall")
        assert (tok.q, tok.r, tok.facing) == (q0, r0, face0)
        assert engine.get_runtime("t1").ac_remaining == ac


def test_rotate_blocked_even_when_both_facings_can_stand() -> None:
    """Mid-turn body hit must refuse the free facing even if start and end stand."""
    nq, nr, _des = _neighbor_needing_free(0, 2)
    grid = default_grid()
    mpp = meters_per_px(grid)
    cx, cy = axial_to_pixel(nq, nr, grid)
    dist, ang = 0.85, 30.0
    rad = math.radians(ang)
    x = cx + math.cos(rad) * dist / mpp
    y = cy + math.sin(rad) * dist / mpp
    px, py = -math.sin(rad), math.cos(rad)
    wall = GeoWall(
        id="w",
        points=[
            (x - px * 0.25 / mpp, y - py * 0.25 / mpp),
            (x + px * 0.25 / mpp, y + py * 0.25 / mpp),
        ],
        mat=GeoMaterialRef(),
    )
    layer = layer_with_geometry(walls={"w": wall})
    engine, tok = _engine(
        ac=8.0,
        rules={**RULES, "hr.weapon_sweep": "off"},
        grid=grid,
        layer=layer,
    )
    engine.get_runtime("t1").stance = "prone"
    tok.facing = 0
    for end_facing in (0, 2):
        probe_end = type(tok)(
            token_id=tok.token_id,
            character_name=tok.character_name,
            layer_id=tok.layer_id,
            q=nq,
            r=nr,
            facing=end_facing,
        )
        assert why_not_stand(
            probe_end,
            engine.map_state,
            stance="prone",
            facing=end_facing,
            tokens=engine.tokens.placements,
            runtimes=engine.impulse_combat.token_runtime,
            rules=engine._house_rules(),
            revision=map_route.passability_revision(),
        ).ok
    result = engine.apply_action("t1", "move", {"target_q": nq, "target_r": nr})
    assert result.success
    assert (tok.q, tok.r) == (nq, nr)
    assert tok.facing == 0
    assert _stand(engine, tok).ok


def test_nub_wall_old_facing_final_pose_valid() -> None:
    nq, nr, des = _neighbor_needing_free(0, 2)
    layer, grid = _nub_layer(nq, nr)
    engine, tok = _engine(ac=8.0, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    tok.facing = 0
    result = _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok, (tok.facing, des, _stand(engine, tok))
    else:
        assert result.success is False
        assert tok.facing == 0


def test_kneeling_nub_final_pose_valid() -> None:
    nq, nr, _des = _neighbor_needing_free(0, 2)
    layer, grid = _nub_layer(nq, nr)
    engine, tok = _engine(ac=8.0, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "kneeling"
    tok.facing = 0
    _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok


@pytest.mark.parametrize("steps", [1, 2, -1, -2])
def test_free_turn_steps_both_directions_keep_valid_pose(steps: int) -> None:
    nq, nr, _des = _neighbor_needing_free(0, steps)
    layer, grid = _nub_layer(nq, nr)
    engine, tok = _engine(ac=8.0, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    tok.facing = 0
    _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok


def test_desired_beyond_60_uses_free_cap_and_valid_pose() -> None:
    # Facing opposite the move: free turn stops at 2 steps, desired stays farther.
    nq, nr, des = _neighbor_needing_free(0, 2)
    engine, tok = _engine(ac=8.0, rules=RULES)
    engine.get_runtime("t1").stance = "prone"
    tok.facing = (des + 6) % 12
    result = _finish_move(engine, tok, nq, nr)
    if result.success and (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok
        assert tok.facing != des or apply_free_facing((des + 6) % 12, des, free_steps=2) == des


def test_capacity_geometric_offset_matches_accepted_facing() -> None:
    nq, nr, _des = _neighbor_needing_free(0, 2)
    layer, grid = _nub_layer(nq, nr)
    engine, tok = _engine(
        ac=8.0,
        rules={"hr.body_footprint": "on", "hr.hex_capacity": "geometric"},
        grid=grid,
        layer=layer,
    )
    engine.get_runtime("t1").stance = "prone"
    tok.facing = 0
    result = _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert result.success
        assert _stand(engine, tok).ok
        # Offset was chosen for the facing that was actually kept.
        again = why_not_stand(
            tok,
            engine.map_state,
            stance="prone",
            facing=tok.facing,
            offset_x=tok.offset_x,
            offset_y=tok.offset_y,
            rules=engine._house_rules(),
            revision=map_route.passability_revision(),
        )
        assert again.ok


def test_partial_move_rechecks_body_on_completion() -> None:
    nq, nr, _des = _neighbor_needing_free(0, 2)
    layer, grid = _bend_layer(nq, nr)
    engine, tok = _engine(ac=0.2, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    # Use the bend start facing if the corridor start is valid; otherwise skip spend.
    di_face = None
    for cand_q, cand_r, _e in axial_neighbors(2, 2, "flat"):
        if (cand_q, cand_r) == (nq, nr):
            di = neighbor_direction_index(2, 2, cand_q, cand_r, "flat")
            des = direction_index_to_facing(di, "flat")
            di_face = (des - 2) % 12
    tok.facing = di_face if di_face is not None else 0
    first = engine.apply_action("t1", "move", {"target_q": nq, "target_r": nr})
    if not first.success:
        assert tok.q == 2
        return
    assert tok.q == 2
    engine.refill_impulse_ac()
    done = _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok
    else:
        assert done.success is False


@pytest.mark.parametrize("stance", ["prone", "kneeling", "standing"])
@pytest.mark.parametrize("facing", [0, 2, 5, 8])
def test_successful_move_leaves_stand_ok(stance: str, facing: int) -> None:
    engine, tok = _engine(ac=8.0, rules=RULES)
    engine.get_runtime("t1").stance = stance
    tok.facing = facing
    for nq, nr, _edge in axial_neighbors(2, 2, "flat"):
        engine2, tok2 = _engine(ac=8.0, rules=RULES)
        engine2.get_runtime("t1").stance = stance
        tok2.facing = facing
        result = _finish_move(engine2, tok2, nq, nr)
        if result.success and (tok2.q, tok2.r) == (nq, nr):
            assert _stand(engine2, tok2).ok, (stance, facing, nq, nr, tok2.facing)


def test_route_through_bend_does_not_leave_body_in_wall() -> None:
    nq = nr = f0 = None
    for cand_q, cand_r, _edge in axial_neighbors(2, 2, "flat"):
        di = neighbor_direction_index(2, 2, cand_q, cand_r, "flat")
        cand_des = direction_index_to_facing(di, "flat")
        start = (cand_des - 2) % 12
        if apply_free_facing(start, cand_des, free_steps=2) == cand_des:
            nq, nr, _des, f0 = cand_q, cand_r, cand_des, start
            break
    layer, grid = _bend_layer(nq, nr)
    engine, tok = _engine(ac=12.0, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    tok.facing = f0
    planned = engine.apply_action("t1", "plan_route_pathfind", {"target_q": nq, "target_r": nr})
    if not planned.success:
        assert _stand(engine, tok).ok or tok.q == 2
        return
    for _ in range(8):
        if (tok.q, tok.r) == (nq, nr):
            break
        engine.refill_impulse_ac()
        cont = engine.apply_action("t1", "continue_route", {})
        if not cont.success:
            break
    if (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok
    else:
        assert tok.q == 2 or _stand(engine, tok).ok


def test_invalid_start_pose_can_rotate_into_valid_pose() -> None:
    nq, nr, _des = _neighbor_needing_free(0, 2)
    layer, grid = _nub_layer(nq, nr)
    engine, tok = _engine(ac=8.0, rules=RULES, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    tok.q, tok.r, tok.facing = nq, nr, 0
    # Old save: already standing in the unchecked pose.
    if _stand(engine, tok).ok:
        pytest.skip("nub does not invalidate facing 0 at dest")
    blocked = why_not_rotate(
        tok,
        engine.map_state,
        new_facing=2,
        stance="prone",
        rules=engine._house_rules(),
        revision=map_route.passability_revision(),
    )
    # Exit into a pose that itself is valid must not be refused solely by i=0.
    dest_ok = why_not_stand(
        tok,
        engine.map_state,
        stance="prone",
        facing=2,
        rules=engine._house_rules(),
    )
    if dest_ok.ok:
        assert blocked.ok
        turn = engine.apply_action("t1", "facing_change_60_120", {"delta_steps": 2})
        assert turn.success
        assert tok.facing == 2
        assert _stand(engine, tok).ok


def test_sweep_allows_body_blocks_does_not_land_invalid() -> None:
    """No held weapon: sweep allows the free turn; body still decides the pose."""
    nq, nr, _des = _neighbor_needing_free(0, 2)
    layer, grid = _nub_layer(nq, nr)
    engine, tok = _engine(ac=8.0, rules={**RULES, "hr.weapon_sweep": "block"}, grid=grid, layer=layer)
    engine.get_runtime("t1").stance = "prone"
    tok.facing = 0
    _finish_move(engine, tok, nq, nr)
    if (tok.q, tok.r) == (nq, nr):
        assert _stand(engine, tok).ok
