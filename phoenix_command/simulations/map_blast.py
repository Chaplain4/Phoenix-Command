"""Map blast centers (Table 5C scatter) and BlastModifier derivation (Table 5B)."""

from __future__ import annotations

from phoenix_command.simulations.los_context import LosContext
import math
import random
from dataclasses import dataclass, field
from typing import Any, Iterable

from phoenix_command.item_database.armor import helmet_locs, iotv_front_vital
from phoenix_command.models.character import Character
from phoenix_command.models.enums import BlastModifier
from phoenix_command.models.hit_result_advanced import ExplosiveShotResult
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import (
    MapLayer,
    MapState,
    TerrainTile,
    WallSegment,
    hex_wall_key,
    layer_has_hex_wall,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import (
    EDGE_NEIGHBORS,
    bearing,
    neighbor_direction_index,
    wall_on_edge,
)
from phoenix_command.simulations.map_los import check_los
from phoenix_command.tables.catalogs.barrier_catalog import resolve_blocks_vision

# Flat screen-CW neighbor order (same 6 deltas as legacy, GUI index order).
AXIAL_NEIGHBORS = EDGE_NEIGHBORS["flat"]

DEFAULT_ENCLOSURE_RAY_HEXES = 4
ROOM_MIN_BLOCKED_RAYS = 4
TRENCH_DEPRESSION_M = 1.0
TRENCH_LIP_NEIGHBOR_MIN = 4
BLAST_SOURCE_HEIGHT_M = 0.2
COMBAT_SUIT_HEAD_BPF = 3
COMBAT_SUIT_CHEST_BPF = 5
INDOOR_LAYER_KINDS = frozenset({"floor", "basement"})
INDOOR_TERRAIN_TYPES = frozenset({"indoor", "enclosed", "small_room", "interior"})
TRENCH_TERRAIN_TYPES = frozenset({"trench", "foxhole"})
DEEP_WATER_TERRAIN = frozenset({"water_deep"})


@dataclass
class BlastVictimSpec:
    token_id: str
    range_hex: int
    dist_m: float
    derived_mods: list[BlastModifier]


@dataclass
class BlastPassSpec:
    center_q: int
    center_r: int
    scatter_hexes: int = 0
    is_long: bool = False
    hit: bool = True
    victims: list[BlastVictimSpec] = field(default_factory=list)


@dataclass
class PendingBlastPackage:
    """Blast geometry + auto modifiers, ready for review or apply."""

    passes: list[BlastPassSpec] = field(default_factory=list)


def scatter_blast_hex(
    aim_q: int,
    aim_r: int,
    shooter_q: int,
    shooter_r: int,
    scatter_hexes: int,
    is_long: bool,
    rng: random.Random | None = None,
    scatter_direction: int | None = None,
) -> tuple[int, int]:
    """Offset the intended hex by Table 5C scatter distance (§3.6).

    - ``scatter_hexes == 1`` with ``scatter_direction`` (1..6): 1-hex random neighbor.
    - ``scatter_hexes > 1`` (or legacy ``scatter_direction is None``): along line of fire.
    """
    if scatter_hexes <= 0:
        return aim_q, aim_r
    rng = rng or random
    if scatter_hexes == 1 and scatter_direction is not None:
        di, dj = AXIAL_NEIGHBORS[(int(scatter_direction) - 1) % 6]
        return aim_q + di, aim_r + dj
    dq = aim_q - shooter_q
    dr = aim_r - shooter_r
    if dq == 0 and dr == 0:
        di, dj = AXIAL_NEIGHBORS[rng.randrange(6)]
        return aim_q + di * scatter_hexes, aim_r + dj * scatter_hexes
    best = max(
        range(6),
        key=lambda i: AXIAL_NEIGHBORS[i][0] * dq + AXIAL_NEIGHBORS[i][1] * dr,
    )
    if is_long:
        di, dj = AXIAL_NEIGHBORS[best]
    else:
        di, dj = AXIAL_NEIGHBORS[(best + 3) % 6]
    return aim_q + di * scatter_hexes, aim_r + dj * scatter_hexes


def _bearing_from_hex(q0: int, r0: int, q1: int, r1: int) -> float:
    return bearing(q0, r0, q1, r1)


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


def _hex_steps(q0: int, r0: int, q1: int, r1: int) -> int:
    dq = q1 - q0
    dr = r1 - r0
    return max(abs(dq), abs(dr), abs(dq + dr))


def scatter_off_target_in_arc(
    aim_q: int,
    aim_r: int,
    shooter_q: int,
    shooter_r: int,
    arc_hexes: float,
    scatter_hexes: int = 1,
    rng: random.Random | None = None,
    *,
    allow_zero_offset: bool = False,
    shooter_facing: int | None = None,
    map_state: MapState | None = None,
) -> tuple[int, int]:
    """Place an off-target grenade transversely across the §3.4 Arc of Fire at ``aim``.

    Both arc edges are clipped to ``shooter_facing ± 30°`` (§2.3 60° Field of Fire;
    falls back to ``shooter->aim ± 30°`` only when ``shooter_facing`` is omitted).
    """
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
    from phoenix_command.session.domains.map_state import HexGridConfig
    from phoenix_command.simulations.hex_frame import facing_to_radians

    rng = rng or random
    dist_hex = _hex_steps(shooter_q, shooter_r, aim_q, aim_r)
    if dist_hex == 0:
        if allow_zero_offset and arc_hexes < 1.0:
            return aim_q, aim_r
        di, dj = AXIAL_NEIGHBORS[rng.randrange(6)]
        return aim_q + di * max(1, scatter_hexes), aim_r + dj * max(1, scatter_hexes)

    grid = map_state.grid if map_state is not None else HexGridConfig()
    max_fof_span = 2.0 * float(dist_hex) * math.tan(math.radians(30.0))
    half_arc = min(max(0.0, float(arc_hexes)) * 0.5, max_fof_span)
    if allow_zero_offset:
        max_lat = int(math.floor(half_arc))
        if max_lat <= 0:
            return aim_q, aim_r
    else:
        max_lat = min(
            max(1, int(round(half_arc))),
            max(1, int(scatter_hexes)),
        )

    sx, sy = axial_to_pixel(shooter_q, shooter_r, grid)
    ax, ay = axial_to_pixel(aim_q, aim_r, grid)
    ux = ax - sx
    uy = ay - sy
    ulen = math.hypot(ux, uy) or 1.0
    ux /= ulen
    uy /= ulen
    # Unit vector perpendicular to line of fire.
    px_u, py_u = -uy, ux
    nx, ny = axial_to_pixel(aim_q + 1, aim_r, grid)
    hex_step_px = math.hypot(nx - ax, ny - ay) or 1.0
    center_bearing = math.atan2(ay - sy, ax - sx)
    fof_center = (
        facing_to_radians(shooter_facing)
        if shooter_facing is not None
        else center_bearing
    )
    fof_half_rad = math.radians(30.0) + 1e-6

    candidates: list[tuple[int, int]] = []
    for dq in range(-max_lat - 1, max_lat + 2):
        for dr in range(-max_lat - 1, max_lat + 2):
            if _hex_steps(0, 0, dq, dr) > max_lat:
                continue
            if dq == 0 and dr == 0:
                if allow_zero_offset:
                    candidates.append((aim_q, aim_r))
                continue
            hq, hr = aim_q + dq, aim_r + dr
            if (hq, hr) == (shooter_q, shooter_r):
                continue
            if abs(_hex_steps(shooter_q, shooter_r, hq, hr) - dist_hex) > 1:
                continue
            hx, hy = axial_to_pixel(hq, hr, grid)
            along = ((hx - ax) * ux + (hy - ay) * uy) / hex_step_px
            perp = ((hx - ax) * px_u + (hy - ay) * py_u) / hex_step_px
            # Reject pure overshoot/undershoot on the shooter->aim axis.
            if abs(perp) < 0.25 or abs(along) > 1.05:
                continue
            if abs(perp) > max(1.0, half_arc) + 0.35:
                continue
            cand_brg = math.atan2(hy - sy, hx - sx)
            if dist_hex > 1 and _angle_diff(cand_brg, fof_center) > fof_half_rad:
                continue
            candidates.append((hq, hr))

    if not candidates:
        if allow_zero_offset:
            return aim_q, aim_r
        # Fallback when target is right on a ±30° FoF edge or dist_hex == 1:
        # prefer adjacent hexes that stay inside FoF, else most perpendicular.
        ranked = sorted(
            AXIAL_NEIGHBORS,
            key=lambda d: (
                0
                if _angle_diff(
                    math.atan2(
                        axial_to_pixel(aim_q + d[0], aim_r + d[1], grid)[1] - sy,
                        axial_to_pixel(aim_q + d[0], aim_r + d[1], grid)[0] - sx,
                    ),
                    fof_center,
                )
                <= fof_half_rad
                else 1,
                abs(
                    _angle_diff(
                        _bearing_from_hex(aim_q, aim_r, aim_q + d[0], aim_r + d[1]),
                        center_bearing,
                    )
                    - (math.pi * 0.5)
                ),
            ),
        )
        in_fof_adj = [
            (aim_q + di, aim_r + dj)
            for di, dj in ranked
            if (aim_q + di, aim_r + dj) != (shooter_q, shooter_r)
            and _angle_diff(
                math.atan2(
                    axial_to_pixel(aim_q + di, aim_r + dj, grid)[1] - sy,
                    axial_to_pixel(aim_q + di, aim_r + dj, grid)[0] - sx,
                ),
                fof_center,
            )
            <= fof_half_rad
        ]
        candidates = in_fof_adj[:2] or [
            (aim_q + di, aim_r + dj)
            for di, dj in ranked[:2]
            if (aim_q + di, aim_r + dj) != (shooter_q, shooter_r)
        ] or [(aim_q + ranked[0][0], aim_r + ranked[0][1])]

    return rng.choice(candidates)


def blast_centers_from_results(
    aim_q: int,
    aim_r: int,
    shooter_q: int,
    shooter_r: int,
    explosive_results: Iterable[ExplosiveShotResult],
    rng: random.Random | None = None,
    map_state: MapState | None = None,
    shooter_facing: int | None = None,
) -> list[tuple[int, int]]:
    """One blast center per grenade: aim hex on hit, scatter hex on miss."""
    centers: list[tuple[int, int]] = []
    for expl in explosive_results:
        if expl.hit:
            centers.append((aim_q, aim_r))
        elif expl.elevation_failed and expl.off_target:
            base_q, base_r = scatter_blast_hex(
                aim_q,
                aim_r,
                shooter_q,
                shooter_r,
                max(1, expl.scatter_hexes),
                expl.is_long,
                rng=rng,
                scatter_direction=expl.scatter_direction,
            )
            arc = expl.arc_of_fire if expl.arc_of_fire is not None else 0.0
            centers.append(
                scatter_off_target_in_arc(
                    base_q,
                    base_r,
                    shooter_q,
                    shooter_r,
                    arc,
                    1,
                    rng=rng,
                    allow_zero_offset=True,
                    shooter_facing=shooter_facing,
                    map_state=map_state,
                )
            )
        elif expl.off_target:
            arc = expl.arc_of_fire if expl.arc_of_fire is not None else 1.0
            centers.append(
                scatter_off_target_in_arc(
                    aim_q,
                    aim_r,
                    shooter_q,
                    shooter_r,
                    arc,
                    max(1, expl.scatter_hexes),
                    rng=rng,
                    shooter_facing=shooter_facing,
                    map_state=map_state,
                )
            )
        elif expl.scatter_hexes > 0:
            centers.append(
                scatter_blast_hex(
                    aim_q,
                    aim_r,
                    shooter_q,
                    shooter_r,
                    expl.scatter_hexes,
                    expl.is_long,
                    rng=rng,
                    scatter_direction=expl.scatter_direction,
                )
            )
        else:
            centers.append((aim_q, aim_r))
    return [_clamp_hex_to_grid(q, r, map_state) for q, r in centers]


def concussion_radius_hexes(explosive_ammo: Any | None) -> int:
    """Max rule hexes where base_concussion > 0 (blast-wave footprint)."""
    best = 0
    for d in getattr(explosive_ammo, "explosive_data", None) or []:
        rh = getattr(d, "range_hexes", None)
        bc = getattr(d, "base_concussion", None) or 0
        if rh is not None and bc > 0:
            best = max(best, int(rh))
    return max(1, best) if best > 0 else DEFAULT_ENCLOSURE_RAY_HEXES


def enclosure_ray_map_hexes(
    rule_hexes: int, meters_per_hex: float = 1.0
) -> int:
    """Convert concussion radius (rule hexes @ 2 m) to map hex steps."""
    mph = max(0.01, float(meters_per_hex))
    return max(1, int(math.ceil(float(rule_hexes) * 2.0 / mph)))


def _clamp_hex_to_grid(
    q: int, r: int, map_state: MapState | None
) -> tuple[int, int]:
    if map_state is None:
        return q, r
    from phoenix_command.gui.utils.hex_geometry import (
        axial_to_offset,
        is_in_bounds,
        offset_to_axial,
    )

    grid = map_state.grid
    if is_in_bounds(q, r, grid):
        return q, r
    col, row = axial_to_offset(q, r, grid)
    col = max(0, min(grid.cols - 1, col))
    row = max(0, min(grid.rows - 1, row))
    return offset_to_axial(col, row, grid)


def layer_has_ceiling(layer: MapLayer | None) -> bool:
    """Roof present: explicit override, else floor/basement kinds."""
    if layer is None:
        return False
    if layer.has_ceiling is True:
        return True
    if layer.has_ceiling is False:
        return False
    return layer.kind in INDOOR_LAYER_KINDS


def _hex_key(q: int, r: int) -> str:
    return f"{q},{r}"


def _layer_for(map_state: MapState | None, layer_id: str) -> MapLayer | None:
    if not map_state:
        return None
    if layer_id:
        found = map_state.get_layer(layer_id)
        if found:
            return found
    for layer in map_state.layers:
        if layer.kind == "ground":
            return layer
    return map_state.layers[0] if map_state.layers else None


def _custom(map_state: MapState | None) -> dict:
    return map_state.custom_barriers if map_state else {}


def _terrain_type(layer: MapLayer | None, q: int, r: int) -> str:
    if not layer:
        return "open"
    tile = layer.terrain.get(_hex_key(q, r))
    if isinstance(tile, TerrainTile):
        return tile.terrain_type or "open"
    return "open"


def _wall_blocks_vision(wall: WallSegment | None, custom: dict) -> bool:
    if wall is None:
        return False
    return bool(resolve_blocks_vision(wall.material, custom))


def _opaque_wall_on_edge(
    layer: MapLayer | None,
    q: int,
    r: int,
    dir_index: int,
    custom: dict,
    orientation: str = "flat",
) -> bool:
    """True if a vision-blocking wall sits on this hex edge (either side). Openings still count."""
    if layer is None or dir_index is None:
        return False
    found = wall_on_edge(layer, q, r, dir_index, orientation)
    if found is not None and _wall_blocks_vision(found[1], custom):
        return True
    nq = q + EDGE_NEIGHBORS.get(orientation, AXIAL_NEIGHBORS)[dir_index % 6][0]
    nr = r + EDGE_NEIGHBORS.get(orientation, AXIAL_NEIGHBORS)[dir_index % 6][1]
    if layer_has_hex_wall(layer, nq, nr):
        if _wall_blocks_vision(layer.walls.get(hex_wall_key(nq, nr)), custom):
            return True
    return False


ENCLOSURE_RAY_Z_M = 1.2


def _geo_los_on(ctx: LosContext) -> bool:
    house_rules = ctx.house_rules
    if not house_rules:
        return True
    return str(house_rules.get("geometry.los", "on")).lower() not in (
        "off",
        "0",
        "false",
        "no",
    )


def _geo_enclosure_hits(
    map_state: MapState,
    tok: TokenPlacement,
    max_hexes: int,
    *,
    ctx: LosContext,
) -> list[bool]:
    """Six axial rays at 1.2 m. True if a geo slab covers that height."""
    hits = [False] * 6
    if not _geo_los_on(ctx):
        return hits
    layer = _layer_for(map_state, tok.layer_id)
    if layer is None:
        return hits
    geometry = getattr(layer, "geometry", None) or {}
    if not (geometry.get("walls") or geometry.get("bodies")):
        return hits
    from phoenix_command.geometry.los import crossings_between
    from phoenix_command.geometry.placement import token_world_position_m
    from phoenix_command.geometry.primitives import Vec2
    from phoenix_command.geometry.world import GeoWorld
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
    from phoenix_command.simulations.map_route import passability_revision

    world = GeoWorld.from_layer(
        layer, map_state.grid, revision=passability_revision()
    )
    origin = token_world_position_m(tok, map_state)
    orientation = map_state.grid.orientation if map_state.grid else "flat"
    neighbors = EDGE_NEIGHBORS.get(orientation, AXIAL_NEIGHBORS)
    reach = max(1, max_hexes) * float(map_state.grid.meters_per_hex or 1.0)
    cx, cy = axial_to_pixel(tok.q, tok.r, map_state.grid)
    for i, (di, dj) in enumerate(neighbors):
        nx, ny = axial_to_pixel(tok.q + di, tok.r + dj, map_state.grid)
        dx, dy = nx - cx, ny - cy
        length_px = math.hypot(dx, dy) or 1.0
        # Pixel delta and meter delta share direction (isotropic mpp).
        ux, uy = dx / length_px, dy / length_px
        end = Vec2(origin.x + ux * reach, origin.y + uy * reach)
        crossings = crossings_between(
            world,
            origin,
            ENCLOSURE_RAY_Z_M,
            end,
            ENCLOSURE_RAY_Z_M,
            layer=layer,
            custom_barriers=_custom(map_state),
        )
        for cr in crossings:
            if cr.z_low - 1e-9 <= ENCLOSURE_RAY_Z_M <= cr.z_high + 1e-9:
                hits[i] = True
                break
    return hits


def count_enclosure_rays(
    map_state: MapState | None,
    tok: TokenPlacement,
    max_hexes: int = DEFAULT_ENCLOSURE_RAY_HEXES,
    *,
    ctx: LosContext,
) -> int:
    """How many of 6 axial rays hit a solid wall within max_hexes."""
    layer = _layer_for(map_state, tok.layer_id)
    custom = _custom(map_state)
    orientation = (
        map_state.grid.orientation if map_state and map_state.grid else "flat"
    )
    neighbors = EDGE_NEIGHBORS.get(orientation, AXIAL_NEIGHBORS)
    blocked_dirs = []
    for di, dj in neighbors:
        cq, cr = tok.q, tok.r
        ray_hit = False
        for _ in range(max(1, max_hexes)):
            nq, nr = cq + di, cr + dj
            edge = neighbor_direction_index(cq, cr, nq, nr, orientation)
            if edge is not None and _opaque_wall_on_edge(
                layer, cq, cr, edge, custom, orientation
            ):
                ray_hit = True
                break
            cq, cr = nq, nr
        blocked_dirs.append(ray_hit)
    if map_state is not None:
        geo_hits = _geo_enclosure_hits(map_state, tok, max_hexes, ctx=ctx)
        blocked_dirs = [a or b for a, b in zip(blocked_dirs, geo_hits)]
    return sum(1 for hit in blocked_dirs if hit)


def _floor_mark(layer: MapLayer | None) -> float:
    if layer is None:
        return 0.0
    return float(layer.elevation)


def surrounding_lip_m(map_state: MapState | None, tok: TokenPlacement) -> float:
    """Highest neighboring floor / berm relative to map elevation units."""
    layer = _layer_for(map_state, tok.layer_id)
    floor = _floor_mark(layer)
    best = floor
    if layer is None:
        return best
    orientation = (
        map_state.grid.orientation if map_state and map_state.grid else "flat"
    )
    neighbors = EDGE_NEIGHBORS.get(orientation, AXIAL_NEIGHBORS)
    for dq, dr in neighbors:
        nq, nr = tok.q + dq, tok.r + dr
        obs = layer.obstacles.get(_hex_key(nq, nr))
        if obs is not None:
            best = max(best, floor + float(obs.height))
        if layer_has_hex_wall(layer, nq, nr):
            wall = layer.walls.get(hex_wall_key(nq, nr))
            if wall is not None:
                best = max(best, floor + float(wall.height))
    return best


def _high_neighbor_count(map_state: MapState | None, tok: TokenPlacement) -> int:
    """How many of 6 neighbors have obstacle/:hex wall ≥ trench lip height."""
    layer = _layer_for(map_state, tok.layer_id)
    if layer is None:
        return 0
    orientation = (
        map_state.grid.orientation if map_state and map_state.grid else "flat"
    )
    neighbors = EDGE_NEIGHBORS.get(orientation, AXIAL_NEIGHBORS)
    count = 0
    for dq, dr in neighbors:
        nq, nr = tok.q + dq, tok.r + dr
        h = 0.0
        obs = layer.obstacles.get(_hex_key(nq, nr))
        if obs is not None:
            h = max(h, float(obs.height))
        if layer_has_hex_wall(layer, nq, nr):
            wall = layer.walls.get(hex_wall_key(nq, nr))
            if wall is not None:
                h = max(h, float(wall.height))
        if h >= TRENCH_DEPRESSION_M:
            count += 1
    return count


def _is_deep_water(layer: MapLayer | None, q: int, r: int) -> bool:
    t = _terrain_type(layer, q, r).lower()
    if t in DEEP_WATER_TERRAIN:
        return True
    return "water" in t and "deep" in t


def _is_indoor_tag(layer: MapLayer | None, q: int, r: int) -> bool:
    """Referee indoor tag (implies roofed interior even without walls)."""
    if layer is None:
        return False
    t = _terrain_type(layer, q, r).lower()
    tagged = t in INDOOR_TERRAIN_TYPES or layer.kind in INDOOR_LAYER_KINDS
    if not tagged:
        return False
    # Explicit has_ceiling=False opts out of roofed indoor.
    if layer.has_ceiling is False:
        return False
    return True


def _is_explicit_trench(layer: MapLayer | None, q: int, r: int) -> bool:
    if layer is None:
        return False
    if layer.kind == "trench":
        return True
    return _terrain_type(layer, q, r).lower() in TRENCH_TERRAIN_TYPES


def _min_front_bpf(character: Character | None, locations) -> float:
    if character is None:
        return 0.0
    prot = character.armor_protection
    vals: list[float] = []
    for loc in locations:
        _pf, bpf = prot.get((loc, True), (0, 0))
        vals.append(float(bpf))
    return min(vals) if vals else 0.0


def has_combat_suit_protection(character: Character | None) -> bool:
    if character is None:
        return False
    head = _min_front_bpf(character, helmet_locs)
    chest = _min_front_bpf(character, iotv_front_vital)
    return head >= COMBAT_SUIT_HEAD_BPF and chest >= COMBAT_SUIT_CHEST_BPF


def _pick_environment(
    map_state: MapState | None,
    victim_tok: TokenPlacement,
    enclosure_max_hexes: int = DEFAULT_ENCLOSURE_RAY_HEXES,
    *,
    ctx: LosContext,
) -> BlastModifier:
    layer = _layer_for(map_state, victim_tok.layer_id)
    if _is_deep_water(layer, victim_tok.q, victim_tok.r):
        return BlastModifier.UNDERWATER

    rays = count_enclosure_rays(
        map_state,
        victim_tok,
        max_hexes=enclosure_max_hexes,
        ctx=ctx,
    )
    enclosed = rays >= ROOM_MIN_BLOCKED_RAYS
    ceiling = layer_has_ceiling(layer)
    indoor = _is_indoor_tag(layer, victim_tok.q, victim_tok.r)
    explicit_trench = _is_explicit_trench(layer, victim_tok.q, victim_tok.r)
    ring_trench = _high_neighbor_count(map_state, victim_tok) >= TRENCH_LIP_NEIGHBOR_MIN

    # Roofed room: referee indoor tag, or enclosed with ceiling
    if indoor or (enclosed and ceiling):
        return BlastModifier.IN_SMALL_ROOM
    # Open-top enclosure (pool/pit) or foxhole / painted trench / deep ring
    if enclosed or explicit_trench or ring_trench:
        return BlastModifier.IN_OPEN_TRENCH
    return BlastModifier.IN_THE_OPEN


def _cover_from_blast(
    map_state: MapState | None,
    blast_q: int,
    blast_r: int,
    victim_tok: TokenPlacement,
    victim_rt: TokenCombatRuntime | None,
    *,
    ctx: LosContext,
) -> list[BlastModifier]:
    if map_state is None:
        return []
    blast_tok = TokenPlacement(
        token_id="_blast",
        q=blast_q,
        r=blast_r,
        layer_id=victim_tok.layer_id,
        character_name="",
    )
    if blast_q == victim_tok.q and blast_r == victim_tok.r:
        return []

    los = check_los(
        map_state,
        blast_tok,
        victim_tok,
        victim_rt,
        source_height=BLAST_SOURCE_HEIGHT_M,
        ctx=ctx,
    )
    if los.blocked:
        return [BlastModifier.BEHIND_SOLID_COVER]
    cover = los.cover
    if cover is None:
        return []
    if cover.through_cover or cover.estimated_cover_pf > 0:
        if not cover.clear_silhouette:
            return [BlastModifier.UNDER_PARTIAL_COVER]
        if cover.estimated_cover_pf >= 1.0:
            return [BlastModifier.UNDER_PARTIAL_COVER]
    return []


def derive_blast_modifiers(
    map_state: MapState | None,
    blast_q: int,
    blast_r: int,
    victim_tok: TokenPlacement,
    victim_char: Character | None = None,
    token_rt: TokenCombatRuntime | None = None,
    enclosure_max_hexes: int | None = None,
    explosive_ammo: Any | None = None,
    *,
    ctx: LosContext,
) -> list[BlastModifier]:
    """One Table 5B environment row plus stacked posture/protection."""
    if enclosure_max_hexes is None:
        rule_hexes = (
            concussion_radius_hexes(explosive_ammo)
            if explosive_ammo is not None
            else DEFAULT_ENCLOSURE_RAY_HEXES
        )
        mph = map_state.grid.meters_per_hex if map_state else 1.0
        enclosure_max_hexes = enclosure_ray_map_hexes(rule_hexes, mph)
    env = _pick_environment(
        map_state,
        victim_tok,
        enclosure_max_hexes=enclosure_max_hexes,
        ctx=ctx,
    )
    mods: list[BlastModifier] = [env]
    rt = token_rt or TokenCombatRuntime()
    if rt.stance == "prone":
        mods.append(BlastModifier.PRONE)
    if has_combat_suit_protection(victim_char):
        mods.append(BlastModifier.IN_COMBAT_SUIT)
    mods.extend(
        _cover_from_blast(
            map_state,
            blast_q,
            blast_r,
            victim_tok,
            rt,
            ctx=ctx,
        )
    )
    return mods
