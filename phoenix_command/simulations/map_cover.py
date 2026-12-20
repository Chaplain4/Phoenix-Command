"""Intervening cover geometry: barrier crossings, height bands, cover PF."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

from phoenix_command.models.enums import AdvancedHitLocation, TargetExposure

if TYPE_CHECKING:
    from phoenix_command.simulations.los_context import LosContext
from phoenix_command.session.domains.map_state import (
    MapLayer,
    MapState,
    Obstacle,
    Opening,
    WallSegment,
    hex_wall_key,
    layer_has_hex_wall,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import (
    line_hexes,
    neighbor_direction_index,
    wall_on_edge,
)
from phoenix_command.tables.catalogs.barrier_catalog import (
    resolve_blocks_vision,
    resolve_protection_factor,
)


def stance_height_range(stance: str) -> tuple[float, float]:
    if stance == "prone":
        return (0.1, 0.5)
    if stance == "kneeling":
        return (0.0, 1.2)
    return (0.0, 1.8)


def muzzle_height(stance: str) -> float:
    if stance == "prone":
        return 0.25
    if stance == "kneeling":
        return 0.95
    return 1.5


def resolve_cover_muzzle_z(
    *,
    shooter_stance: str,
    shooter_ready: str = "holstered",
    shooter_weapon: Any | None = None,
    source_height: float | None = None,
) -> float:
    """Actual muzzle Z for cover rays: ``source_height`` wins; else stance + ready dz.

    Holstered / no pose → stance height (dz 0). Never below the floor.
    """
    if source_height is not None:
        return max(0.0, float(source_height))
    from phoenix_command.geometry.primitives import Vec2
    from phoenix_command.geometry.weapon import weapon_segment

    ws = weapon_segment(
        Vec2(0.0, 0.0),
        0.0,
        shooter_weapon,
        shooter_ready,
        shooter_stance,
    )
    return max(0.0, float(ws.muzzle_z))


def _effective_cover_muzzle(
    *,
    shooter_stance: str,
    source_height: float | None,
    muzzle_z: float | None,
) -> float:
    if source_height is not None:
        return max(0.0, float(source_height))
    if muzzle_z is not None:
        return max(0.0, float(muzzle_z))
    return muzzle_height(shooter_stance)


def _normalized_y_for_location(location: AdvancedHitLocation) -> tuple[float, float]:
    """Normalized body Y (0=head top, 1=feet) from body zone polygons."""
    try:
        from phoenix_command.gui.widgets.body_zones import LOCATION_TO_ZONE
    except Exception:
        LOCATION_TO_ZONE = {}
    zone = LOCATION_TO_ZONE.get(location)
    if zone is None:
        return (0.3, 0.5)
    ys = [p[1] for p in zone.front_polygon]
    if not ys:
        return (0.3, 0.5)
    return (min(ys), max(ys))


def location_height_band(
    location: AdvancedHitLocation,
    target_stance: str,
) -> tuple[float, float]:
    """Absolute height band (m AGL) for a hit location given target stance."""
    body_low, body_high = stance_height_range(target_stance)
    span = max(0.01, body_high - body_low)
    y0, y1 = _normalized_y_for_location(location)
    # Body diagram Y increases downward; map to height decreasing from body_high.
    h_high = body_high - y0 * span
    h_low = body_high - y1 * span
    if h_low > h_high:
        h_low, h_high = h_high, h_low
    return (h_low, h_high)


@dataclass
class BarrierCrossing:
    """A vertical slab of material crossed by the line of fire."""

    pf: float
    z_low: float
    z_high: float
    label: str
    blocks_vision: bool = True
    # Fraction along shooter→target hex line (0 at shooter, 1 at target)
    path_t: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {
            "pf": self.pf,
            "z_low": self.z_low,
            "z_high": self.z_high,
            "label": self.label,
            "blocks_vision": self.blocks_vision,
            "path_t": self.path_t,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BarrierCrossing":
        return cls(
            pf=float(data.get("pf", 0)),
            z_low=float(data.get("z_low", 0)),
            z_high=float(data.get("z_high", 0)),
            label=str(data.get("label", "")),
            blocks_vision=bool(data.get("blocks_vision", True)),
            path_t=float(data.get("path_t", 0.5)),
        )


# Body-height sample fractions (shared by vertical + lateral classify).
COVER_SAMPLE_FRACTIONS: tuple[float, ...] = (0.1, 0.3, 0.5, 0.7, 0.9)
# Fractions used as "fire heights" vs peek-only (top sample) for Table 4E Around.
COVER_FIRE_FRACTIONS: tuple[float, ...] = (0.1, 0.3, 0.5, 0.7)
COVER_PEEK_FRACTION: float = 0.9
LATERAL_COLUMNS: tuple[str, ...] = ("L", "C", "R")


@dataclass
class CoverAnalysis:
    """Pre-shot cover classification for odds / exposure."""

    blocked: bool = False
    clear_silhouette: bool = True
    through_cover: bool = False
    nonblocking: bool = False
    visible_exposures: list[TargetExposure] = field(default_factory=list)
    crossings: list[BarrierCrossing] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    note_keys: list[dict] = field(default_factory=list)
    estimated_cover_pf: float = 0.0
    # §5.5 / Phase 1b lateral occlusion (3 columns × 5 heights)
    visibility_fraction: float = 1.0
    column_crossings: dict[str, list[BarrierCrossing]] = field(default_factory=dict)
    # "fire_around" | "look_around" | None (center-ray / agreed / off)
    lateral_table4e: str | None = None
    # Stance + ready dz (or grenade source_height); used by PF / process_hit.
    muzzle_z: float | None = None



def _layer(map_state: MapState | None, layer_id: str) -> MapLayer | None:
    if not map_state:
        return None
    return map_state.get_layer(layer_id)


def _custom(map_state: MapState | None) -> dict:
    return map_state.custom_barriers if map_state else {}


def _opening_is_clear(opening: Opening) -> bool:
    """Open or broken openings leave a clear LOS gap."""
    return opening.state in ("open", "broken")


def _opening_gap(opening: Opening, wall_height: float) -> tuple[float, float]:
    if opening.kind == "door":
        return 0.0, max(float(opening.head_height), wall_height)
    return float(opening.sill_height), float(opening.head_height)


def _wall_slabs(
    wall: WallSegment,
    path_t: float,
    label_prefix: str,
    custom: dict,
    extra_openings: list[Opening] | None = None,
) -> list[BarrierCrossing]:
    """Solid wall bands with open gaps and closed leaf/glass slabs."""
    pf = wall.resolved_pf(custom)
    blocks_vision = resolve_blocks_vision(wall.material, custom)
    height = max(0.0, float(wall.height))
    if height <= 0:
        return []

    openings = list(wall.openings) + list(extra_openings or [])
    solid: list[tuple[float, float]] = [(0.0, height)]
    leaf_slabs: list[BarrierCrossing] = []

    for opening in openings:
        gap_lo, gap_hi = _opening_gap(opening, height)
        if gap_hi <= gap_lo:
            continue
        if _opening_is_clear(opening):
            solid = _subtract_interval(solid, gap_lo, gap_hi)
            continue
        # Closed/locked: replace wall band with leaf/glass material.
        solid = _subtract_interval(solid, gap_lo, gap_hi)
        leaf_mat = opening.default_material(wall.material)
        leaf_pf = resolve_protection_factor(leaf_mat, 0.25, custom, None)
        leaf_vision = resolve_blocks_vision(leaf_mat, custom)
        leaf_slabs.append(
            BarrierCrossing(
                pf=leaf_pf,
                z_low=gap_lo,
                z_high=min(gap_hi, height),
                label=f"{label_prefix} {opening.kind} PF={leaf_pf:.1f}",
                blocks_vision=leaf_vision,
                path_t=path_t,
            )
        )

    out: list[BarrierCrossing] = []
    for z0, z1 in solid:
        if z1 - z0 < 0.01:
            continue
        out.append(
            BarrierCrossing(
                pf=pf,
                z_low=z0,
                z_high=z1,
                label=f"{label_prefix} PF={pf:.1f}",
                blocks_vision=blocks_vision,
                path_t=path_t,
            )
        )
    out.extend(leaf_slabs)
    return out


def _subtract_interval(
    bands: list[tuple[float, float]],
    gap_lo: float,
    gap_hi: float,
) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for a, b in bands:
        if gap_hi <= a or gap_lo >= b:
            result.append((a, b))
            continue
        if gap_lo > a:
            result.append((a, min(b, gap_lo)))
        if gap_hi < b:
            result.append((max(a, gap_hi), b))
    return [(a, b) for a, b in result if b - a > 0.01]


def _obstacle_crossing(
    obs: Obstacle,
    path_t: float,
    label: str,
    custom: dict,
) -> BarrierCrossing | None:
    h = max(0.0, float(obs.height))
    if h <= 0:
        return None
    return BarrierCrossing(
        pf=obs.resolved_pf(custom),
        z_low=0.0,
        z_high=h,
        label=label,
        blocks_vision=obs.resolved_blocks_vision(custom),
        path_t=path_t,
    )


def _geo_los_enabled(ctx: "LosContext") -> bool:
    house_rules = ctx.house_rules
    if not house_rules:
        return True
    return str(house_rules.get("geometry.los", "on")).lower() not in (
        "off",
        "0",
        "false",
        "no",
    )


def _token_center_m(map_state: MapState, token: TokenPlacement, world):
    from phoenix_command.geometry.placement import token_world_position_m

    del world
    return token_world_position_m(token, map_state)


def body_width_across_m(stance: str) -> float:
    """Target body width across the fire line (§5.2), meters."""
    st = (stance or "standing").lower()
    if st == "prone":
        return 0.55
    if st == "kneeling":
        return 0.6
    return 0.56  # standing circle diameter (2 × 0.28 m)


def lateral_column_offsets_m(stance: str) -> dict[str, float]:
    """L/C/R offsets along the left-normal to the fire line (meters)."""
    half = body_width_across_m(stance) * 0.5
    return {"L": -half, "C": 0.0, "R": half}


def _lateral_occlusion_enabled(ctx: "LosContext | None") -> bool:
    if ctx is None:
        return True
    rules = getattr(ctx, "house_rules", None) or {}
    return str(rules.get("hr.lateral_occlusion", "on")).lower() not in (
        "off",
        "0",
        "false",
        "no",
    )


def gather_barrier_crossings(
    map_state: MapState | None,
    shooter: TokenPlacement,
    target: TokenPlacement,
    *,
    ctx: "LosContext",
    shooter_stance: str | None = None,
    target_stance: str | None = None,
    lateral_offset_m: float = 0.0,
    shooter_ready: str = "holstered",
    shooter_weapon: Any | None = None,
    source_height: float | None = None,
) -> list[BarrierCrossing]:
    """Collect material slabs along shooter→target hex line (+ free geo when on).

    ``lateral_offset_m`` shifts the free-geo ray at the target end along the
    left-normal to the fire line (legacy hex edges stay identical for all columns).
    Free-geo ray origin is the muzzle tip when a ready segment exists (§5.5);
    legacy hex edges are unchanged.
    """
    if not map_state:
        return []
    custom = _custom(map_state)
    orientation = map_state.grid.orientation if map_state.grid else "flat"
    shooter_layer = _layer(map_state, shooter.layer_id)
    target_layer = _layer(map_state, target.layer_id)
    # Deduplicate when both tokens share a layer (avoid double PF).
    mid_layers: list[MapLayer] = []
    for layer in (shooter_layer, target_layer):
        if layer is not None and layer not in mid_layers:
            mid_layers.append(layer)
    line = line_hexes(shooter.q, shooter.r, target.q, target.r)
    if len(line) < 2:
        return []
    n_seg = max(1, len(line) - 1)
    crossings: list[BarrierCrossing] = []

    def _add_edge_wall(
        layer: MapLayer,
        q: int,
        r: int,
        nq: int,
        nr: int,
        path_t: float,
        label_prefix: str,
    ) -> None:
        edge = neighbor_direction_index(q, r, nq, nr, orientation)
        if edge is None:
            return
        found = wall_on_edge(layer, q, r, edge, orientation)
        if found is None:
            return
        key, wall = found
        crossings.extend(
            _wall_slabs(wall, path_t, f"{label_prefix} ({key})", custom)
        )

    def _edge_openings_for_hex(
        layer: MapLayer, hex_i: int
    ) -> list[Opening]:
        """Openings on edges where the fire line enters/leaves this hex."""
        openings: list[Opening] = []
        if hex_i > 0:
            pq, pr = line[hex_i - 1]
            q, r = line[hex_i]
            edge = neighbor_direction_index(q, r, pq, pr, orientation)
            if edge is not None:
                found = wall_on_edge(layer, q, r, edge, orientation)
                if found:
                    openings.extend(found[1].openings)
        if hex_i + 1 < len(line):
            q, r = line[hex_i]
            nq, nr = line[hex_i + 1]
            edge = neighbor_direction_index(q, r, nq, nr, orientation)
            if edge is not None:
                found = wall_on_edge(layer, q, r, edge, orientation)
                if found:
                    openings.extend(found[1].openings)
        return openings

    # Edge crossings between consecutive hexes (includes shooter→first step).
    for i in range(len(line) - 1):
        q, r = line[i]
        nq, nr = line[i + 1]
        path_t = (i + 0.5) / n_seg
        for layer in mid_layers:
            _add_edge_wall(layer, q, r, nq, nr, path_t, "Wall")

    # Mid-hex obstacles / solid hex-walls (not endpoints).
    for i in range(1, len(line) - 1):
        q, r = line[i]
        path_t = i / n_seg
        for layer in mid_layers:
            obs = layer.obstacles.get(f"{q},{r}")
            if obs is not None:
                c = _obstacle_crossing(obs, path_t, f"Obstacle ({q},{r})", custom)
                if c:
                    crossings.append(c)
            if layer_has_hex_wall(layer, q, r):
                wall = layer.walls.get(hex_wall_key(q, r))
                if wall:
                    crossings.extend(
                        _wall_slabs(
                            wall,
                            path_t,
                            f"Hex wall ({q},{r})",
                            custom,
                            extra_openings=_edge_openings_for_hex(layer, i),
                        )
                    )

    # Target hex cover (facade already counted as last edge; hex-wall / obstacle).
    if target_layer is not None:
        tq, tr = line[-1]
        path_t = 1.0
        if layer_has_hex_wall(target_layer, tq, tr):
            wall = target_layer.walls.get(hex_wall_key(tq, tr))
            if wall:
                crossings.extend(
                    _wall_slabs(
                        wall,
                        path_t,
                        f"Hex wall cover ({tq},{tr})",
                        custom,
                        extra_openings=_edge_openings_for_hex(
                            target_layer, len(line) - 1
                        ),
                    )
                )
        obs = target_layer.obstacles.get(f"{tq},{tr}")
        if obs is not None:
            c = _obstacle_crossing(
                obs, path_t, f"Cover obstacle ({tq},{tr})", custom
            )
            if c:
                crossings.append(c)

    # Free geometry (meters) — house_rules geometry.los=off → skip.
    if _geo_los_enabled(ctx):
        crossings.extend(
            _gather_geo_crossings(
                map_state,
                shooter,
                target,
                mid_layers,
                custom,
                revision=ctx.revision,
                shooter_stance=shooter_stance or "standing",
                target_stance=target_stance or "standing",
                lateral_offset_m=float(lateral_offset_m),
                shooter_ready=shooter_ready,
                shooter_weapon=shooter_weapon,
                source_height=source_height,
            )
        )

    return crossings


def _offset_point_along_left_normal(p0, p1, offset_m: float, *, eps: float):
    """Shift ``p1`` by ``offset_m`` along the left-normal of p0→p1."""
    from phoenix_command.geometry.primitives import Vec2

    if abs(offset_m) <= eps:
        return p1
    dx = float(p1.x) - float(p0.x)
    dy = float(p1.y) - float(p0.y)
    length = (dx * dx + dy * dy) ** 0.5
    if length <= eps:
        return p1
    nx, ny = -dy / length, dx / length
    return Vec2(float(p1.x) + nx * offset_m, float(p1.y) + ny * offset_m)


def _muzzle_origin_m(
    map_state: MapState,
    shooter: TokenPlacement,
    world,
    *,
    shooter_stance: str,
    shooter_ready: str,
    shooter_weapon: Any | None,
    source_height: float | None,
):
    """Geo-ray origin: muzzle tip + z, else hex center (holstered / no segment / blast)."""
    from phoenix_command.geometry.weapon import weapon_segment
    from phoenix_command.simulations.hex_frame import facing_to_radians

    center = _token_center_m(map_state, shooter, world)
    if source_height is not None:
        return center, float(source_height)
    ws = weapon_segment(
        center,
        facing_to_radians(int(getattr(shooter, "facing", 0) or 0)),
        shooter_weapon,
        shooter_ready,
        shooter_stance,
    )
    if ws.segment is None:
        return center, float(ws.muzzle_z)
    # Segment is shoulder→muzzle; tip is .b
    return ws.segment.b, float(ws.muzzle_z)


def _gather_geo_crossings(
    map_state: MapState,
    shooter: TokenPlacement,
    target: TokenPlacement,
    mid_layers: list[MapLayer],
    custom: dict,
    *,
    revision: int,
    shooter_stance: str,
    target_stance: str,
    lateral_offset_m: float = 0.0,
    shooter_ready: str = "holstered",
    shooter_weapon: Any | None = None,
    source_height: float | None = None,
) -> list[BarrierCrossing]:
    from phoenix_command.geometry.los import crossings_between
    from phoenix_command.geometry.world import GeoWorld

    out: list[BarrierCrossing] = []
    cache: dict = {}
    # Aim at body mid of target stance for slab filter.
    t_lo, t_hi = stance_height_range(target_stance)
    z1 = 0.5 * (t_lo + t_hi)
    for layer in mid_layers:
        geo = getattr(layer, "geometry", None) or {}
        walls = geo.get("walls") or {}
        bodies = geo.get("bodies") or {}
        if not walls and not bodies:
            continue
        world = GeoWorld.from_layer(layer, map_state.grid, revision=revision, cache=cache)
        p0, z0 = _muzzle_origin_m(
            map_state,
            shooter,
            world,
            shooter_stance=shooter_stance,
            shooter_ready=shooter_ready,
            shooter_weapon=shooter_weapon,
            source_height=source_height,
        )
        p1 = _token_center_m(map_state, target, world)
        p1 = _offset_point_along_left_normal(
            p0, p1, lateral_offset_m, eps=world.eps_m
        )
        for gc in crossings_between(
            world, p0, z0, p1, z1, layer=layer, custom_barriers=custom
        ):
            out.append(
                BarrierCrossing(
                    pf=gc.pf,
                    z_low=gc.z_low,
                    z_high=gc.z_high,
                    label=gc.label,
                    blocks_vision=gc.blocks_vision,
                    path_t=gc.path_t,
                )
            )
    return out




def _ray_height_at(
    muzzle: float,
    part_mid: float,
    path_t: float,
) -> float:
    t = max(0.0, min(1.0, path_t))
    return muzzle + (part_mid - muzzle) * t


def _slab_intersects(crossing: BarrierCrossing, z: float) -> bool:
    return crossing.z_low <= z <= crossing.z_high


def lateral_column_for_location(
    location: AdvancedHitLocation,
    *,
    target_facing: int | None = None,
    target_q: int | None = None,
    target_r: int | None = None,
    shooter_q: int | None = None,
    shooter_r: int | None = None,
    grid: Any | None = None,
) -> str:
    """Map hit location → L/C/R via anatomical side × fire-line left-normal (§5.5).

    Dot product of target anatomical-left (facing+90°) with the left-normal of
    shooter→target: >+0.38 → L, <−0.38 → R, else C. HEAD/CHEST (no side) → C.
    Same-hex → C for sided zones (treated as front / no lateral).
    """
    import math

    try:
        from phoenix_command.gui.widgets.body_zones import LOCATION_TO_ZONE
    except Exception:
        LOCATION_TO_ZONE = {}
    zone = LOCATION_TO_ZONE.get(location)
    side = getattr(zone, "side", None) if zone is not None else None
    if side not in ("left", "right"):
        return "C"

    # Prefer angle geometry when facing + hexes are supplied.
    have_geo = (
        target_facing is not None
        and target_q is not None
        and target_r is not None
        and shooter_q is not None
        and shooter_r is not None
    )
    if have_geo:
        if int(target_q) == int(shooter_q) and int(target_r) == int(shooter_r):
            return "C"
        from phoenix_command.simulations.hex_frame import bearing, facing_to_radians

        fire = bearing(shooter_q, shooter_r, target_q, target_r, grid)
        nx, ny = -math.sin(fire), math.cos(fire)
        left_ang = facing_to_radians(int(target_facing)) + math.pi / 2.0
        lx, ly = math.cos(left_ang), math.sin(left_ang)
        ax, ay = (lx, ly) if side == "left" else (-lx, -ly)
        proj = ax * nx + ay * ny
        if proj > 0.38:
            return "L"
        if proj < -0.38:
            return "R"
        return "C"

    return "C"


def cover_pf_for_location(
    crossings: list[BarrierCrossing],
    location: AdvancedHitLocation,
    target_stance: str,
    shooter_stance: str,
    *,
    source_height: float | None = None,
    muzzle_z: float | None = None,
    column_crossings: dict[str, list[BarrierCrossing]] | None = None,
    lateral_table4e: str = "",
    target_facing: int | None = None,
    target_q: int | None = None,
    target_r: int | None = None,
    shooter_q: int | None = None,
    shooter_r: int | None = None,
    grid: Any | None = None,
) -> float:
    """Sum PF of solid slabs intersected by muzzle→hit-location ray.

    Side-band PF only when ``lateral_table4e`` is fire_around/look_around.
    Empty column list → PF 0. Angle kwargs are required for side-band PF.
    """
    use = crossings
    mode = str(lateral_table4e or "")
    use_side = mode in ("fire_around", "look_around")
    if column_crossings is not None and use_side:
        if (
            target_facing is None
            or target_q is None
            or target_r is None
            or shooter_q is None
            or shooter_r is None
        ):
            raise TypeError(
                "side-band PF requires target_facing, target_q/r, shooter_q/r"
            )
        col = lateral_column_for_location(
            location,
            target_facing=int(target_facing),
            target_q=int(target_q),
            target_r=int(target_r),
            shooter_q=int(shooter_q),
            shooter_r=int(shooter_r),
            grid=grid,
        )
        if col in column_crossings:
            use = column_crossings[col]
        # else keep center crossings
    if not use:
        return 0.0
    h_lo, h_hi = location_height_band(location, target_stance)
    part_mid = (h_lo + h_hi) / 2.0
    muzzle = _effective_cover_muzzle(
        shooter_stance=shooter_stance,
        source_height=source_height,
        muzzle_z=muzzle_z,
    )
    total = 0.0
    for c in use:
        z = _ray_height_at(muzzle, part_mid, c.path_t)
        if _slab_intersects(c, z):
            total += c.pf
    return total




def _stance_exposures(stance: str) -> list[TargetExposure]:
    if stance == "prone":
        return [TargetExposure.PRONE_EXPOSED, TargetExposure.LOW_PRONE, TargetExposure.HEAD]
    if stance == "kneeling":
        return [
            TargetExposure.KNEELING_EXPOSED,
            TargetExposure.HEAD,
            TargetExposure.BODY,
            TargetExposure.ARMS,
        ]
    return [
        TargetExposure.STANDING_EXPOSED,
        TargetExposure.HEAD,
        TargetExposure.BODY,
        TargetExposure.LEGS,
        TargetExposure.ARMS,
    ]


def _cover_exposures() -> list[TargetExposure]:
    return [
        TargetExposure.LOOKING_OVER_COVER,
        TargetExposure.FIRING_OVER_COVER,
        TargetExposure.HEAD,
        TargetExposure.BODY,
        TargetExposure.ARMS,
    ]


def classify_cover_for_shot(
    crossings: list[BarrierCrossing],
    *,
    pen: float | None,
    target_stance: str,
    shooter_stance: str,
    moved: bool = False,
    source_height: float | None = None,
    muzzle_z: float | None = None,
) -> CoverAnalysis:
    """
    Classify LOF vs body height samples.

    Without pen: optical rules only (opaque slabs block vision unless cleared over).
    With pen: opaque + PF>=PEN is ballistic block; PF<PEN is nonblocking.
    ``source_height`` overrides muzzle height (e.g. grenade on floor ≈ 0.2 m).
    ``muzzle_z`` is stance + ready dz when ``source_height`` is unset.
    """
    from phoenix_command.simulations.note_keys import append_keyed_note

    notes: list[str] = []
    note_keys: list[dict] = []
    for c in crossings:
        vision = "opaque" if c.blocks_vision else "transparent"
        append_keyed_note(
            notes,
            note_keys,
            "{label} [{z_low:.1f}-{z_high:.1f}m, {vision}]",
            label=c.label,
            z_low=c.z_low,
            z_high=c.z_high,
            vision=vision,
        )

    body_low, body_high = stance_height_range(target_stance)
    muzzle = _effective_cover_muzzle(
        shooter_stance=shooter_stance,
        source_height=source_height,
        muzzle_z=muzzle_z,
    )
    sample_clear, any_penetrable, any_opaque_block, max_pf_on_body = (
        _sample_column_optics(
            crossings,
            muzzle=muzzle,
            body_low=body_low,
            body_high=body_high,
            pen=pen,
        )
    )
    any_clear = any(sample_clear)

    analysis = CoverAnalysis(
        crossings=list(crossings),
        notes=notes,
        note_keys=note_keys,
        estimated_cover_pf=max_pf_on_body,
        visibility_fraction=1.0 if any_clear and not (any_opaque_block or any_penetrable) else (
            0.0 if not any_clear else sum(1 for x in sample_clear if x) / len(sample_clear)
        ),
        muzzle_z=muzzle,
    )

    if any_clear:
        if any_opaque_block or any_penetrable:
            # Partial clear over/around opaque cover
            analysis.through_cover = True
            analysis.clear_silhouette = False
            analysis.visible_exposures = _cover_exposures()
            append_keyed_note(
                analysis.notes,
                analysis.note_keys,
                "Partial body visible over/through cover",
            )
        else:
            # Fully clear optically (may still have transparent glass PF on hit)
            analysis.clear_silhouette = True
            exposures = _stance_exposures(target_stance)
            if moved and target_stance == "standing":
                exposures = [TargetExposure.RUNNING] + exposures
            analysis.visible_exposures = exposures
            append_keyed_note(analysis.notes, analysis.note_keys, "Clear silhouette")
        return analysis

    if any_penetrable or (pen is not None and max_pf_on_body > 0 and pen > max_pf_on_body):
        # Nonblocking: full stance exposure, PF on hits behind material
        analysis.nonblocking = True
        analysis.through_cover = True
        analysis.clear_silhouette = False
        analysis.visible_exposures = _stance_exposures(target_stance)
        append_keyed_note(
            analysis.notes,
            analysis.note_keys,
            "Nonblocking cover (PEN > PF); full target size",
        )
        return analysis

    # Fully opaque / blocking with no clear band
    analysis.blocked = True
    analysis.clear_silhouette = False
    analysis.visibility_fraction = 0.0
    append_keyed_note(
        analysis.notes, analysis.note_keys, "LOS blocked by opaque cover"
    )
    return analysis


def _sample_column_optics(
    crossings: list[BarrierCrossing],
    *,
    muzzle: float,
    body_low: float,
    body_high: float,
    pen: float | None,
) -> tuple[list[bool], bool, bool, float]:
    """Per-sample optical clear flags + penetrable/opaque aggregates."""
    sample_clear: list[bool] = []
    any_penetrable = False
    any_opaque_block = False
    max_pf_on_body = 0.0
    span = body_high - body_low
    for f in COVER_SAMPLE_FRACTIONS:
        part_z = body_low + span * f
        vision_blocked = False
        ballistic_pf = 0.0
        for c in crossings:
            z = _ray_height_at(muzzle, part_z, c.path_t)
            if not _slab_intersects(c, z):
                continue
            ballistic_pf += c.pf
            if c.blocks_vision:
                vision_blocked = True
        max_pf_on_body = max(max_pf_on_body, ballistic_pf)
        if not vision_blocked:
            sample_clear.append(True)
            continue
        if pen is None:
            any_opaque_block = True
            sample_clear.append(False)
            continue
        if ballistic_pf <= 0:
            sample_clear.append(True)
        elif pen > ballistic_pf:
            any_penetrable = True
            sample_clear.append(False)
        else:
            any_opaque_block = True
            sample_clear.append(False)
    return sample_clear, any_penetrable, any_opaque_block, max_pf_on_body


def _column_has_fire_clear(sample_clear: list[bool]) -> bool:
    """True if any fire-height sample (not peek-only) is optically clear."""
    for f, clear in zip(COVER_SAMPLE_FRACTIONS, sample_clear):
        if clear and f in COVER_FIRE_FRACTIONS:
            return True
    return False


def _column_has_any_clear(sample_clear: list[bool]) -> bool:
    return any(sample_clear)


def _analysis_signature(a: CoverAnalysis) -> tuple:
    return (
        bool(a.blocked),
        bool(a.clear_silhouette),
        bool(a.through_cover),
        bool(a.nonblocking),
    )


def _column_verdict(a: CoverAnalysis) -> str:
    if a.blocked:
        return "blocked"
    if a.nonblocking:
        return "nonblocking"
    if a.through_cover:
        return "through"
    return "clear"


def classify_cover_for_shot_lateral(
    map_state: MapState | None,
    shooter: TokenPlacement,
    target: TokenPlacement,
    *,
    ctx: "LosContext",
    pen: float | None,
    target_stance: str,
    shooter_stance: str,
    moved: bool = False,
    source_height: float | None = None,
    shooter_ready: str = "holstered",
    shooter_weapon: Any | None = None,
) -> CoverAnalysis:
    """3 columns × 5 heights → Table 4E Look/Fire Around (§5.5 / Phase 1b).

    ``hr.lateral_occlusion=off`` → center ray only (legacy parity); geo origin
    still uses the muzzle when a ready segment exists.
    """
    gather_kw = dict(
        shooter_stance=shooter_stance,
        target_stance=target_stance,
        shooter_ready=shooter_ready,
        shooter_weapon=shooter_weapon,
        source_height=source_height,
    )
    muzzle_z = resolve_cover_muzzle_z(
        shooter_stance=shooter_stance,
        shooter_ready=shooter_ready,
        shooter_weapon=shooter_weapon,
        source_height=source_height,
    )
    if not _lateral_occlusion_enabled(ctx):
        crossings = gather_barrier_crossings(
            map_state,
            shooter,
            target,
            ctx=ctx,
            lateral_offset_m=0.0,
            **gather_kw,
        )
        analysis = classify_cover_for_shot(
            crossings,
            pen=pen,
            target_stance=target_stance,
            shooter_stance=shooter_stance,
            moved=moved,
            source_height=source_height,
            muzzle_z=muzzle_z,
        )
        analysis.column_crossings = {"C": list(crossings)}
        analysis.lateral_table4e = None
        analysis.muzzle_z = muzzle_z
        return analysis

    offsets = lateral_column_offsets_m(target_stance)
    col_crossings: dict[str, list[BarrierCrossing]] = {}
    col_analyses: dict[str, CoverAnalysis] = {}
    col_samples: dict[str, list[bool]] = {}
    body_low, body_high = stance_height_range(target_stance)
    muzzle = muzzle_z

    for col in LATERAL_COLUMNS:
        cx = gather_barrier_crossings(
            map_state,
            shooter,
            target,
            ctx=ctx,
            lateral_offset_m=offsets[col],
            **gather_kw,
        )
        col_crossings[col] = cx
        analysis = classify_cover_for_shot(
            cx,
            pen=pen,
            target_stance=target_stance,
            shooter_stance=shooter_stance,
            moved=moved,
            source_height=source_height,
            muzzle_z=muzzle_z,
        )
        col_analyses[col] = analysis
        sample_clear, _, _, _ = _sample_column_optics(
            cx,
            muzzle=muzzle,
            body_low=body_low,
            body_high=body_high,
            pen=pen,
        )
        col_samples[col] = sample_clear

    center = col_analyses["C"]
    sigs = {_analysis_signature(a) for a in col_analyses.values()}
    n_visible = sum(1 for s in col_samples.values() if _column_has_any_clear(s))
    n_fire = sum(1 for s in col_samples.values() if _column_has_fire_clear(s))
    visibility = n_visible / float(len(LATERAL_COLUMNS))
    verdicts = {c: _column_verdict(a) for c, a in col_analyses.items()}

    # All columns agree → exposure + PF as center ray (required parity).
    # Mixed-PF all-blocked shares a signature with a uniform wall; skip
    # agree-return so the "all lateral columns" branch stays reachable (F1).
    mixed_all_blocked = all(a.blocked for a in col_analyses.values()) and len(
        {a.estimated_cover_pf for a in col_analyses.values()}
    ) > 1
    if len(sigs) == 1 and not mixed_all_blocked:
        out = center
        out.column_crossings = {k: list(v) for k, v in col_crossings.items()}
        out.crossings = list(col_crossings["C"])
        out.visibility_fraction = visibility if not out.blocked else 0.0
        out.lateral_table4e = None
        out.muzzle_z = muzzle_z
        # Keep center-ray notes unchanged (LOS/PF golden parity).
        return out

    # No optical clear: blocked only if all 3 blocked; else nonblocking mix.
    if n_visible == 0:
        if all(v == "blocked" for v in verdicts.values()):
            out = CoverAnalysis(
                blocked=True,
                clear_silhouette=False,
                crossings=list(col_crossings["C"]),
                column_crossings={k: list(v) for k, v in col_crossings.items()},
                estimated_cover_pf=max(
                    a.estimated_cover_pf for a in col_analyses.values()
                ),
                visibility_fraction=0.0,
                lateral_table4e=None,
                muzzle_z=muzzle_z,
                notes=["LOS blocked on all lateral columns"],
                note_keys=[{"key": "LOS blocked on all lateral columns", "args": {}}],
            )
            return out
        nb_cols = [c for c, v in verdicts.items() if v == "nonblocking"]
        if nb_cols:
            if center.nonblocking:
                best_c = "C"
            else:
                best_c = max(
                    nb_cols, key=lambda c: col_analyses[c].estimated_cover_pf
                )
            best = col_analyses[best_c]
            out = CoverAnalysis(
                blocked=False,
                clear_silhouette=False,
                through_cover=True,
                nonblocking=True,
                visible_exposures=_stance_exposures(target_stance),
                crossings=list(col_crossings[best_c]),
                column_crossings={k: list(v) for k, v in col_crossings.items()},
                estimated_cover_pf=float(best.estimated_cover_pf),
                visibility_fraction=0.0,
                lateral_table4e=None,
                muzzle_z=muzzle_z,
                notes=[
                    "Nonblocking cover on lateral columns (PEN > PF); "
                    "no optical clear"
                ],
                note_keys=[
                    {
                        "key": "Nonblocking cover on lateral columns (PEN > PF); no optical clear",
                        "args": {},
                    }
                ],
            )
            return out
        # Fallback: treat as blocked if somehow no clear and no nonblocking
        out = CoverAnalysis(
            blocked=True,
            clear_silhouette=False,
            crossings=list(col_crossings["C"]),
            column_crossings={k: list(v) for k, v in col_crossings.items()},
            estimated_cover_pf=max(
                a.estimated_cover_pf for a in col_analyses.values()
            ),
            visibility_fraction=0.0,
            lateral_table4e=None,
            muzzle_z=muzzle_z,
            notes=["LOS blocked on all lateral columns"],
            note_keys=[{"key": "LOS blocked on all lateral columns", "args": {}}],
        )
        return out

    # Partial: Fire Around if ≥1 fire-height clear column; else Look Around.
    if n_fire >= 1:
        exposures = [
            TargetExposure.FIRING_OVER_COVER,
            TargetExposure.HEAD,
            TargetExposure.BODY,
            TargetExposure.ARMS,
        ]
        mode = "fire_around"
        note = "Fire Around (Table 4E): clear column at fire heights"
    else:
        exposures = [
            TargetExposure.LOOKING_OVER_COVER,
            TargetExposure.HEAD,
        ]
        mode = "look_around"
        note = "Look Around (Table 4E): peek-only clear column(s)"

    occluded_pf = max(
        (
            a.estimated_cover_pf
            for a in col_analyses.values()
            if a.blocked or a.through_cover
        ),
        default=center.estimated_cover_pf,
    )
    out = CoverAnalysis(
        blocked=False,
        clear_silhouette=False,
        through_cover=True,
        nonblocking=False,
        visible_exposures=exposures,
        crossings=list(col_crossings["C"]),
        column_crossings={k: list(v) for k, v in col_crossings.items()},
        estimated_cover_pf=float(occluded_pf),
        visibility_fraction=visibility,
        lateral_table4e=mode,
        muzzle_z=muzzle_z,
        notes=[note, f"visible_columns={n_visible}/3 fire_clear={n_fire}"],
        note_keys=[
            {"key": note, "args": {}},
            {
                "key": "visible_columns={n_visible}/3 fire_clear={n_fire}",
                "args": {"n_visible": n_visible, "n_fire": n_fire},
            },
        ],
    )
    return out


