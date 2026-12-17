"""Map domain: multi-layer hex grid for tactical maps."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

_logger = logging.getLogger(__name__)


def _hex_key(q: int, r: int) -> str:
    return f"{q},{r}"


HEX_WALL_EDGE = "hex"


def _wall_key(q: int, r: int, edge: int | str) -> str:
    return f"{q},{r}:{edge}"


def hex_wall_key(q: int, r: int) -> str:
    """Key for a wall that fills an entire hex cell."""
    return _wall_key(q, r, HEX_WALL_EDGE)


def _parse_hex_key(key: str) -> tuple[int, int]:
    q, r = key.split(",")
    return int(q), int(r)


def _parse_wall_key(key: str) -> tuple[int, int, int | str]:
    coords, edge = key.rsplit(":", 1)
    q, r = coords.split(",")
    if edge == HEX_WALL_EDGE:
        return int(q), int(r), HEX_WALL_EDGE
    return int(q), int(r), int(edge)


def is_hex_wall_key(key: str) -> bool:
    return key.endswith(f":{HEX_WALL_EDGE}")


def layer_has_hex_wall(layer: "MapLayer | None", q: int, r: int) -> bool:
    if not layer:
        return False
    return hex_wall_key(q, r) in layer.walls


@dataclass
class HexGridConfig:
    """Hex grid layout and scale."""

    orientation: str = "flat"  # "flat" or "pointy"
    size: float = 24.0  # hex radius in pixels
    origin_x: float = 0.0
    origin_y: float = 0.0
    meters_per_hex: float = 1.0
    cols: int = 20
    rows: int = 20

    def to_dict(self) -> dict:
        return {
            "orientation": self.orientation,
            "size": self.size,
            "origin_x": self.origin_x,
            "origin_y": self.origin_y,
            "meters_per_hex": self.meters_per_hex,
            "cols": self.cols,
            "rows": self.rows,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "HexGridConfig":
        return cls(
            orientation=data.get("orientation", "flat"),
            size=float(data.get("size", 24.0)),
            origin_x=float(data.get("origin_x", 0.0)),
            origin_y=float(data.get("origin_y", 0.0)),
            meters_per_hex=float(data.get("meters_per_hex", 1.0)),
            cols=int(data.get("cols", 20)),
            rows=int(data.get("rows", 20)),
        )


@dataclass
class BackgroundImage:
    """Layer background image embedded as base64."""

    data_b64: str = ""
    mime: str = "image/png"
    offset_x: float = 0.0
    offset_y: float = 0.0
    scale: float = 1.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    fit_mode: str = "manual"  # "manual" | "fit_grid" | "stretch_grid"
    rotation: float = 0.0
    opacity: float = 1.0

    def to_dict(self) -> dict:
        return {
            "data_b64": self.data_b64,
            "mime": self.mime,
            "offset_x": self.offset_x,
            "offset_y": self.offset_y,
            "scale": self.scale,
            "scale_x": self.scale_x,
            "scale_y": self.scale_y,
            "fit_mode": self.fit_mode,
            "rotation": self.rotation,
            "opacity": self.opacity,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "BackgroundImage | None":
        if not data:
            return None
        legacy_scale = float(data.get("scale", 1.0))
        scale_x = float(data["scale_x"]) if "scale_x" in data else legacy_scale
        scale_y = float(data["scale_y"]) if "scale_y" in data else legacy_scale
        return cls(
            data_b64=data.get("data_b64", ""),
            mime=data.get("mime", "image/png"),
            offset_x=float(data.get("offset_x", 0.0)),
            offset_y=float(data.get("offset_y", 0.0)),
            scale=legacy_scale,
            scale_x=scale_x,
            scale_y=scale_y,
            fit_mode=data.get("fit_mode", "manual"),
            rotation=float(data.get("rotation", 0.0)),
            opacity=float(data.get("opacity", 1.0)),
        )


@dataclass
class LayerStair:
    """Link from a hex cell to another map layer (stairs/ladder)."""

    target_layer_id: str
    label: str = ""
    source_layer_id: str = ""

    def to_dict(self) -> dict:
        return {
            "target_layer_id": self.target_layer_id,
            "label": self.label,
            "source_layer_id": self.source_layer_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "LayerStair":
        return cls(
            target_layer_id=data.get("target_layer_id", ""),
            label=data.get("label", ""),
            source_layer_id=data.get("source_layer_id", ""),
        )


@dataclass
class HexCondition:
    """Combat conditions on a hex cell (visibility, tags)."""

    visibility: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "visibility": list(self.visibility),
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "HexCondition":
        return cls(
            visibility=list(data.get("visibility", [])),
            tags=list(data.get("tags", [])),
        )


@dataclass
class TerrainTile:
    """Terrain on a hex cell."""

    terrain_type: str = "open"
    movement_cost: int = 1
    color: str = "#88cc88"

    def to_dict(self) -> dict:
        return {
            "terrain_type": self.terrain_type,
            "movement_cost": self.movement_cost,
            "color": self.color,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TerrainTile":
        return cls(
            terrain_type=data.get("terrain_type", "open"),
            movement_cost=int(data.get("movement_cost", 1)),
            color=data.get("color", "#88cc88"),
        )


@dataclass
class Obstacle:
    """Obstacle occupying a hex cell."""

    height: float = 1.0
    material: str = "common_furniture"
    thickness: float = 1.0  # inches per Table 7C
    protection_factor: float | None = None  # override; None = compute from catalog
    blocks_movement: bool = True
    # None = use material blocks_vision; bool = force optical LOS behavior
    blocks_los: bool | None = None

    def to_dict(self) -> dict:
        result: dict[str, Any] = {
            "height": self.height,
            "material": self.material,
            "thickness": self.thickness,
            "blocks_movement": self.blocks_movement,
        }
        if self.blocks_los is not None:
            result["blocks_los"] = self.blocks_los
        if self.protection_factor is not None:
            result["protection_factor"] = self.protection_factor
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "Obstacle":
        pf = data.get("protection_factor")
        blocks_los = data.get("blocks_los", None)
        if blocks_los is not None:
            blocks_los = bool(blocks_los)
        return cls(
            height=float(data.get("height", 1.0)),
            material=data.get("material", "common_furniture"),
            thickness=float(data.get("thickness", 1.0)),
            protection_factor=float(pf) if pf is not None else None,
            blocks_movement=bool(data.get("blocks_movement", True)),
            blocks_los=blocks_los,
        )

    def resolved_pf(self, custom_barriers: dict | None = None) -> float:
        from phoenix_command.tables.catalogs.barrier_catalog import resolve_protection_factor
        return resolve_protection_factor(
            self.material, self.thickness, custom_barriers, self.protection_factor
        )

    def resolved_blocks_vision(self, custom_barriers: dict | None = None) -> bool:
        from phoenix_command.tables.catalogs.barrier_catalog import resolve_blocks_vision
        return resolve_blocks_vision(self.material, custom_barriers, self.blocks_los)

    def tooltip_text(self, custom_barriers: dict | None = None) -> str:
        from phoenix_command.tables.catalogs.barrier_catalog import BUILTIN_BARRIERS
        mat = BUILTIN_BARRIERS.get(self.material)
        name = mat.name if mat else self.material
        pf = self.resolved_pf(custom_barriers)
        vision = self.resolved_blocks_vision(custom_barriers)
        return (
            f"Obstacle: {name}\n"
            f"Height: {self.height:.1f} m\n"
            f"Thickness: {self.thickness:.2f}\"\n"
            f"PF: {pf:.1f}\n"
            f"Blocks movement: {self.blocks_movement}\n"
            f"Blocks vision: {vision}"
        )


@dataclass
class Opening:
    """Window or door on a wall segment."""

    kind: str = "window"  # "window" or "door"
    state: str = "closed"  # "locked", "closed", "open", "broken"
    position: float = 0.5  # 0..1 along edge
    sill_height: float = 0.9
    head_height: float = 2.1
    # Optional leaf/glass material; defaults applied in map_cover slabs.
    material: str = ""

    def to_dict(self) -> dict:
        result = {
            "kind": self.kind,
            "state": self.state,
            "position": self.position,
            "sill_height": self.sill_height,
            "head_height": self.head_height,
        }
        if self.material:
            result["material"] = self.material
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "Opening":
        return cls(
            kind=data.get("kind", "window"),
            state=data.get("state", "closed"),
            position=float(data.get("position", 0.5)),
            sill_height=float(data.get("sill_height", 0.9)),
            head_height=float(data.get("head_height", 2.1)),
            material=str(data.get("material", "") or ""),
        )

    def default_material(self, wall_material: str = "") -> str:
        """Leaf/glass id for closed openings.

        Explicit ``Opening.material`` wins. Door leaf otherwise follows a
        ``door_*`` wall id, then exterior wood for structural walls, else
        interior wood (PF 0.3).
        """
        if self.material:
            return self.material
        if self.kind != "door":
            return "window_glass"
        wm = (wall_material or "").lower()
        if wm.startswith("door_"):
            return wall_material
        interior_walls = (
            "wall_wood_interior",
            "wall_wood_interior_plaster",
            "wall_interior",
        )
        if wm.startswith("wall_") and not any(wm.startswith(p) for p in interior_walls):
            return "door_exterior_wood"
        return "door_interior_wood"


def _normalize_wall_material(material: str) -> str:
    if material == "cinder_block":
        return "wall_cinder_block"
    return material


@dataclass
class WallSegment:
    """Wall along a hex edge."""

    material: str = "wall_cinder_block"
    thickness: float = 8.0  # inches
    protection_factor: float | None = None
    height: float = 2.5
    openings: list[Opening] = field(default_factory=list)

    def to_dict(self) -> dict:
        result: dict[str, Any] = {
            "material": self.material,
            "thickness": self.thickness,
            "height": self.height,
            "openings": [o.to_dict() for o in self.openings],
        }
        if self.protection_factor is not None:
            result["protection_factor"] = self.protection_factor
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "WallSegment":
        pf = data.get("protection_factor")
        raw = data.get("material", "wall_cinder_block")
        return cls(
            material=_normalize_wall_material(str(raw)),
            thickness=float(data.get("thickness", 8.0)),
            protection_factor=float(pf) if pf is not None else None,
            height=float(data.get("height", 2.5)),
            openings=[Opening.from_dict(o) for o in data.get("openings", [])],
        )

    def resolved_pf(self, custom_barriers: dict | None = None) -> float:
        from phoenix_command.tables.catalogs.barrier_catalog import resolve_protection_factor
        return resolve_protection_factor(
            self.material, self.thickness, custom_barriers, self.protection_factor
        )

    def tooltip_text(self, custom_barriers: dict | None = None) -> str:
        from phoenix_command.tables.catalogs.barrier_catalog import (
            BUILTIN_BARRIERS,
            resolve_blocks_vision,
        )
        mat = BUILTIN_BARRIERS.get(self.material)
        name = mat.name if mat else self.material
        pf = self.resolved_pf(custom_barriers)
        vision = resolve_blocks_vision(self.material, custom_barriers)
        openings = ", ".join(f"{o.kind}({o.state})" for o in self.openings) or "none"
        return (
            f"Wall: {name}\n"
            f"Height: {self.height:.1f} m\n"
            f"Thickness: {self.thickness:.2f}\"\n"
            f"PF: {pf:.1f}\n"
            f"Blocks vision: {vision}\n"
            f"Openings: {openings}"
        )


@dataclass
class CustomBarrierMaterial:
    """User-defined barrier material with custom PF."""

    id: str
    name: str
    protection_factor: float
    blocks_vision: bool = True

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "protection_factor": self.protection_factor,
            "blocks_vision": self.blocks_vision,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CustomBarrierMaterial":
        return cls(
            id=data.get("id", ""),
            name=data.get("name", ""),
            protection_factor=float(data.get("protection_factor", 0.0)),
            blocks_vision=bool(data.get("blocks_vision", True)),
        )


def _quantize_px_pair(pt: tuple[float, float] | list[float]) -> tuple[float, float]:
    from phoenix_command.geometry.primitives import quantize_px

    return quantize_px(float(pt[0])), quantize_px(float(pt[1]))


@dataclass
class GeoMaterialRef:
    """Material / height slab for free geometry elements."""

    material: str = "wall_cinder_block"
    thickness: float = 8.0
    protection_factor: float | None = None
    blocks_los: bool | None = None
    z_low: float = 0.0
    z_high: float = 2.5

    def to_dict(self) -> dict:
        result: dict[str, Any] = {
            "material": self.material,
            "thickness": self.thickness,
            "z_low": self.z_low,
            "z_high": self.z_high,
        }
        if self.protection_factor is not None:
            result["protection_factor"] = self.protection_factor
        if self.blocks_los is not None:
            result["blocks_los"] = self.blocks_los
        return result

    @classmethod
    def from_dict(cls, data: dict | None) -> "GeoMaterialRef":
        data = data or {}
        pf = data.get("protection_factor")
        blocks_los = data.get("blocks_los", None)
        if blocks_los is not None:
            blocks_los = bool(blocks_los)
        return cls(
            material=str(data.get("material", "wall_cinder_block")),
            thickness=float(data.get("thickness", 8.0)),
            protection_factor=float(pf) if pf is not None else None,
            blocks_los=blocks_los,
            z_low=float(data.get("z_low", 0.0)),
            z_high=float(data.get("z_high", 2.5)),
        )


@dataclass
class GeoDoorLeaf:
    """Door leaf hinged on a GeoOpening. Angle 0 is closed."""

    hinge_at: str = "s0"  # "s0" | "s1"
    swing: int = 1  # +1 / -1, wall normal side
    open_angle_deg: float = 90.0
    angle_deg: float = 0.0
    mat: GeoMaterialRef = field(
        default_factory=lambda: GeoMaterialRef(
            material="door_interior_wood", thickness=1.0, z_high=2.1
        )
    )

    def to_dict(self) -> dict:
        return {
            "hinge_at": self.hinge_at,
            "swing": int(self.swing),
            "open_angle_deg": float(self.open_angle_deg),
            "angle_deg": float(self.angle_deg),
            "mat": self.mat.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "GeoDoorLeaf":
        data = data or {}
        swing = int(data.get("swing", 1) or 1)
        if swing not in (-1, 1):
            swing = 1 if swing >= 0 else -1
        hinge = str(data.get("hinge_at", "s0") or "s0")
        if hinge not in ("s0", "s1"):
            hinge = "s0"
        mat_raw = data.get("mat")
        if isinstance(mat_raw, dict):
            mat = GeoMaterialRef.from_dict(mat_raw)
        else:
            mat = GeoMaterialRef(material="door_interior_wood", thickness=1.0, z_high=2.1)
        return cls(
            hinge_at=hinge,
            swing=swing,
            open_angle_deg=float(data.get("open_angle_deg", 90.0)),
            angle_deg=float(data.get("angle_deg", 0.0)),
            mat=mat,
        )


def default_door_material(wall_material: str) -> str:
    """Interior wood unless the wall material is structural / already a door id."""
    wm = (wall_material or "").lower()
    if wm.startswith("door_"):
        return wall_material
    interior_walls = (
        "wall_wood_interior",
        "wall_wood_interior_plaster",
        "wall_interior",
    )
    if wm.startswith("wall_") and not any(wm.startswith(p) for p in interior_walls):
        return "door_exterior_wood"
    return "door_interior_wood"


def default_door_leaf(wall_material: str = "", *, head_height: float = 2.1) -> GeoDoorLeaf:
    """In-memory leaf for a geo door that was saved without a ``door`` key."""
    return GeoDoorLeaf(
        mat=GeoMaterialRef(
            material=default_door_material(wall_material),
            thickness=1.0,
            z_high=float(head_height),
        )
    )


@dataclass
class GeoOpening:
    """Window / doorway / door cut along a GeoWall."""

    kind: str = "doorway"  # window | doorway | door
    s0: float = 0.0
    s1: float = 0.9
    sill_height: float = 0.0
    head_height: float = 2.1
    state: str = "closed"
    door: GeoDoorLeaf | None = None

    def to_dict(self) -> dict:
        result = {
            "kind": self.kind,
            "s0": self.s0,
            "s1": self.s1,
            "sill_height": self.sill_height,
            "head_height": self.head_height,
            "state": self.state,
        }
        if self.door is not None:
            result["door"] = self.door.to_dict()
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "GeoOpening":
        raw_door = data.get("door")
        door = GeoDoorLeaf.from_dict(raw_door) if isinstance(raw_door, dict) else None
        return cls(
            kind=str(data.get("kind", "doorway")),
            s0=float(data.get("s0", 0.0)),
            s1=float(data.get("s1", 0.9)),
            sill_height=float(data.get("sill_height", 0.0)),
            head_height=float(data.get("head_height", 2.1)),
            state=str(data.get("state", "closed")),
            door=door,
        )


@dataclass
class GeoWall:
    """Freeform wall polyline in scene pixels."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    points: list[tuple[float, float]] = field(default_factory=list)
    closed: bool = False
    width_m: float = 0.15
    mat: GeoMaterialRef = field(default_factory=GeoMaterialRef)
    blocks_movement: bool = True
    openings: list[GeoOpening] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "points": [_quantize_px_pair(p) for p in self.points],
            "closed": self.closed,
            "width_m": self.width_m,
            "mat": self.mat.to_dict(),
            "blocks_movement": self.blocks_movement,
            "openings": [o.to_dict() for o in self.openings],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GeoWall":
        pts = [
            (float(p[0]), float(p[1]))
            for p in data.get("points", [])
            if isinstance(p, (list, tuple)) and len(p) >= 2
        ]
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            points=pts,
            closed=bool(data.get("closed", False)),
            width_m=float(data.get("width_m", 0.15)),
            mat=GeoMaterialRef.from_dict(data.get("mat")),
            blocks_movement=bool(data.get("blocks_movement", True)),
            openings=[GeoOpening.from_dict(o) for o in data.get("openings", [])],
        )


@dataclass
class GeoBody:
    """Closed polygon obstacle (furniture, column) in scene pixels."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    polygon: list[tuple[float, float]] = field(default_factory=list)
    mat: GeoMaterialRef = field(
        default_factory=lambda: GeoMaterialRef(
            material="common_furniture", thickness=1.0, z_high=0.75
        )
    )
    blocks_movement: bool = True
    climbable: bool = False
    label: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "polygon": [_quantize_px_pair(p) for p in self.polygon],
            "mat": self.mat.to_dict(),
            "blocks_movement": self.blocks_movement,
            "climbable": self.climbable,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GeoBody":
        poly = [
            (float(p[0]), float(p[1]))
            for p in data.get("polygon", [])
            if isinstance(p, (list, tuple)) and len(p) >= 2
        ]
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            polygon=poly,
            mat=GeoMaterialRef.from_dict(data.get("mat")),
            blocks_movement=bool(data.get("blocks_movement", True)),
            climbable=bool(data.get("climbable", False)),
            label=str(data.get("label", "")),
        )


def empty_layer_geometry() -> dict[str, Any]:
    return {"version": 1, "walls": {}, "bodies": {}}


def geometry_to_dict(geometry: dict[str, Any] | None) -> dict[str, Any]:
    """Serialize MapLayer.geometry; always includes version/walls/bodies."""
    geo = geometry or empty_layer_geometry()
    walls_in = geo.get("walls") or {}
    bodies_in = geo.get("bodies") or {}
    walls_out: dict[str, Any] = {}
    for wid, wall in walls_in.items():
        if isinstance(wall, GeoWall):
            walls_out[str(wid)] = wall.to_dict()
        elif isinstance(wall, dict):
            walls_out[str(wid)] = GeoWall.from_dict({**wall, "id": wall.get("id", wid)}).to_dict()
    bodies_out: dict[str, Any] = {}
    for bid, body in bodies_in.items():
        if isinstance(body, GeoBody):
            bodies_out[str(bid)] = body.to_dict()
        elif isinstance(body, dict):
            bodies_out[str(bid)] = GeoBody.from_dict({**body, "id": body.get("id", bid)}).to_dict()
    return {"version": int(geo.get("version", 1)), "walls": walls_out, "bodies": bodies_out}


def geometry_from_dict(data: dict | None) -> dict[str, Any]:
    if not data:
        return empty_layer_geometry()
    walls = {
        str(k): GeoWall.from_dict({**v, "id": v.get("id", k)} if isinstance(v, dict) else {"id": k})
        for k, v in (data.get("walls") or {}).items()
    }
    bodies = {
        str(k): GeoBody.from_dict({**v, "id": v.get("id", k)} if isinstance(v, dict) else {"id": k})
        for k, v in (data.get("bodies") or {}).items()
    }
    return {"version": int(data.get("version", 1)), "walls": walls, "bodies": bodies}


@dataclass
class MapLayer:
    """One elevation layer of the map."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = "Ground"
    kind: str = "ground"  # ground, floor, basement, trench
    elevation: int = 0
    # None = auto from kind (floor/basement → ceiling); True/False = override
    has_ceiling: bool | None = None
    background: BackgroundImage | None = None
    annotations_b64: str = ""  # freehand PNG overlay; does not alter background
    annotations_mime: str = "image/png"
    terrain: dict[str, TerrainTile] = field(default_factory=dict)
    obstacles: dict[str, Obstacle] = field(default_factory=dict)
    walls: dict[str, WallSegment] = field(default_factory=dict)
    stairs: dict[str, LayerStair] = field(default_factory=dict)
    conditions: dict[str, HexCondition] = field(default_factory=dict)
    # Free geometry (schema map ≥4); empty dict shape always serializable.
    geometry: dict[str, Any] = field(default_factory=empty_layer_geometry)
    default_visibility: str = "GOOD_VISIBILITY"
    visible: bool = True
    opacity: float = 1.0

    def to_dict(self) -> dict:
        result = {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "elevation": self.elevation,
            "background": self.background.to_dict() if self.background else None,
            "annotations_b64": self.annotations_b64,
            "annotations_mime": self.annotations_mime,
            "terrain": {k: v.to_dict() for k, v in self.terrain.items()},
            "obstacles": {k: v.to_dict() for k, v in self.obstacles.items()},
            "walls": {k: v.to_dict() for k, v in self.walls.items()},
            "stairs": {k: v.to_dict() for k, v in self.stairs.items()},
            "conditions": {k: v.to_dict() for k, v in self.conditions.items()},
            "geometry": geometry_to_dict(self.geometry),
            "default_visibility": self.default_visibility,
            "visible": self.visible,
            "opacity": self.opacity,
        }
        if self.has_ceiling is not None:
            result["has_ceiling"] = self.has_ceiling
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "MapLayer":
        raw_ceiling = data.get("has_ceiling", None)
        has_ceiling: bool | None
        if raw_ceiling is None:
            has_ceiling = None
        else:
            has_ceiling = bool(raw_ceiling)
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            name=data.get("name", "Ground"),
            kind=data.get("kind", "ground"),
            elevation=int(data.get("elevation", 0)),
            has_ceiling=has_ceiling,
            background=BackgroundImage.from_dict(data.get("background")),
            annotations_b64=data.get("annotations_b64", "") or "",
            annotations_mime=data.get("annotations_mime", "image/png") or "image/png",
            terrain={
                k: TerrainTile.from_dict(v) for k, v in data.get("terrain", {}).items()
            },
            obstacles={
                k: Obstacle.from_dict(v) for k, v in data.get("obstacles", {}).items()
            },
            walls={
                k: WallSegment.from_dict(v) for k, v in data.get("walls", {}).items()
            },
            stairs={
                k: LayerStair.from_dict(v) for k, v in data.get("stairs", {}).items()
            },
            conditions={
                k: HexCondition.from_dict(v)
                for k, v in data.get("conditions", {}).items()
            },
            geometry=geometry_from_dict(data.get("geometry")),
            default_visibility=data.get("default_visibility", "GOOD_VISIBILITY"),
            visible=bool(data.get("visible", True)),
            opacity=float(data.get("opacity", 1.0)),
        )


@dataclass
class MapState:
    """Multi-layer hex map document."""

    grid: HexGridConfig = field(default_factory=HexGridConfig)
    layers: list[MapLayer] = field(default_factory=list)
    active_layer_id: str = ""
    hide_inactive_layers: bool = False
    custom_barriers: dict[str, CustomBarrierMaterial] = field(default_factory=dict)
    # Stable map identity for edit history (not Python id(); not part of revision).
    uid: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Edge index convention: screen_cw_v1 matches GUI hex_corners / nearest_edge.
    edge_convention: str = "screen_cw_v1"
    # True when field was present on load / set by migrate / new map. If False
    # (legacy file without the field), to_dict omits it so CLI can still migrate.
    edge_convention_explicit: bool = True
    # Set by migrate_edge_convention.py after engine→GUI key rewrite; blocks
    # a second --force. Empty means unset (omit from JSON).
    edge_keys_migrated_from: str = ""
    # Legacy fields for backward compatibility
    width: int = 0
    height: int = 0
    hexes: dict[str, int] = field(default_factory=dict)
    obstacles_legacy: dict[str, str] = field(default_factory=dict)

    def ensure_default_layer(self) -> MapLayer:
        if not self.layers:
            layer = MapLayer(name="Ground", kind="ground", elevation=0)
            self.layers.append(layer)
            self.active_layer_id = layer.id
            return layer
        if not self.active_layer_id:
            self.active_layer_id = self.layers[0].id
        for layer in self.layers:
            if layer.id == self.active_layer_id:
                return layer
        self.active_layer_id = self.layers[0].id
        return self.layers[0]

    def get_active_layer(self) -> MapLayer:
        return self.ensure_default_layer()

    def get_layer(self, layer_id: str) -> MapLayer | None:
        for layer in self.layers:
            if layer.id == layer_id:
                return layer
        return None

    def to_dict(self) -> dict:
        self.ensure_default_layer()
        if not self.uid:
            self.uid = str(uuid.uuid4())
        result: dict[str, Any] = {
            "grid": self.grid.to_dict(),
            "layers": [layer.to_dict() for layer in self.layers],
            "active_layer_id": self.active_layer_id,
            "hide_inactive_layers": self.hide_inactive_layers,
            "custom_barriers": {
                k: v.to_dict() for k, v in self.custom_barriers.items()
            },
            "uid": self.uid,
        }
        # Only stamp convention when it was explicit (file/migrate/new map).
        # Omitting keeps CLI `--from engine` usable after open→save of legacy files.
        if self.edge_convention_explicit:
            result["edge_convention"] = self.edge_convention or "screen_cw_v1"
        if self.edge_keys_migrated_from:
            result["edge_keys_migrated_from"] = self.edge_keys_migrated_from
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "MapState":
        if "layers" in data:
            layers = [MapLayer.from_dict(layer) for layer in data.get("layers", [])]
            custom = {
                k: CustomBarrierMaterial.from_dict(v)
                for k, v in data.get("custom_barriers", {}).items()
            }
            had_convention = "edge_convention" in data and bool(data.get("edge_convention"))
            convention = str(data.get("edge_convention") or "")
            migrated_from = str(data.get("edge_keys_migrated_from") or "")
            grid = HexGridConfig.from_dict(data.get("grid", {}))
            uid = str(data.get("uid") or "").strip() or str(uuid.uuid4())
            state = cls(
                grid=grid,
                layers=layers,
                active_layer_id=data.get("active_layer_id", ""),
                hide_inactive_layers=bool(data.get("hide_inactive_layers", False)),
                custom_barriers=custom,
                uid=uid,
                edge_convention=convention or "screen_cw_v1",
                edge_convention_explicit=had_convention,
                edge_keys_migrated_from=migrated_from,
            )
            state.ensure_default_layer()
            # Missing field: runtime assumes screen-CW; do not auto-remap or stamp
            # on save. Scripted engine maps need CLI migrate (--force if already stamped).
            if not had_convention:
                from phoenix_command.simulations.hex_frame import (
                    looks_like_engine_edge_keys,
                )

                orientation = grid.orientation or "flat"
                if any(
                    looks_like_engine_edge_keys(layer.walls, orientation)
                    for layer in state.layers
                ):
                    _logger.warning(
                        "Map has no edge_convention and edge keys look like legacy "
                        "engine numbering. Walls were NOT remapped (editor maps would "
                        "break). If this is a scripted map, run: "
                        "python tools/migrate_edge_convention.py --from engine <file> "
                        "(--force if edge_convention stamped wrongly; do not --force "
                        "editor maps)"
                    )
            return state

        # Legacy stub format migration
        state = cls(
            width=data.get("width", 0),
            height=data.get("height", 0),
            hexes=dict(data.get("hexes", {})),
            obstacles_legacy=dict(data.get("obstacles", {})),
        )
        layer = MapLayer(name="Ground", kind="ground", elevation=0)
        for key, tile_id in state.hexes.items():
            layer.terrain[key] = TerrainTile(
                terrain_type=f"tile_{tile_id}",
                movement_cost=1,
            )
        for key, obstacle_type in state.obstacles_legacy.items():
            layer.obstacles[key] = Obstacle(material=obstacle_type)
        state.layers = [layer]
        state.active_layer_id = layer.id
        return state


def rules_hexes(meters: float) -> float:
    """Convert meters to rulebook hexes (1 rule hex = 2 m)."""
    return meters / 2.0


def rule_range_hexes(meters: float) -> int:
    """Integer rule-hex range with half-up rounding (avoid banker's round)."""
    import math

    return max(1, int(math.floor(rules_hexes(meters) + 0.5)))
