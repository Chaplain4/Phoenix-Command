from dataclasses import dataclass, field
from typing import List, Optional, TYPE_CHECKING

from phoenix_command.models.enums import AdvancedHitLocation, SituationStanceModifier4B, VisibilityModifier4C, TargetOrientation, IncapacitationEffect, TargetExposure
from phoenix_command.models.recovery import Recovery
from phoenix_command.tables.advanced_rules.knock_down import KnockDownEffect

if TYPE_CHECKING:
    from phoenix_command.models.character import Character


@dataclass
class DamageResult:
    location: AdvancedHitLocation
    damage: int = 0
    shock: int = 0
    excess_epen: float = 0.0
    is_disabled: bool = False
    weapon_damaged: bool = False
    pierced_organs: List[str] = field(default_factory=list)


@dataclass
class ShotParameters:
    """Parameters for a single shot."""
    aim_time_ac: int
    situation_stance_modifiers: List[SituationStanceModifier4B]
    visibility_modifiers: List[VisibilityModifier4C]
    target_orientation: TargetOrientation = TargetOrientation.FRONT_REAR
    shooter_speed_hex_per_impulse: float = 0.0
    target_speed_hex_per_impulse: float = 0.0
    reflexive_duck_shooter: bool = False
    reflexive_duck_target: bool = False
    custom_eal_modifiers: List[tuple] = field(default_factory=list)  # (label, alm)
    # Intervening cover (§3.8): manual override wins over geometric barriers
    cover_pf: float = 0.0
    intervening_barriers: Optional[list] = None  # list[BarrierCrossing] from map
    # §5.5 side-band PF: L/C/R crossings + geometry for column pick
    cover_column_crossings: Optional[dict] = None
    cover_orientation: Optional[str] = None
    cover_lateral_table4e: str = ""
    cover_target_facing: Optional[int] = None
    cover_target_q: Optional[int] = None
    cover_target_r: Optional[int] = None
    cover_shooter_q: Optional[int] = None
    cover_shooter_r: Optional[int] = None
    cover_grid: Optional[object] = None  # HexGridConfig for bearing / side map
    cover_muzzle_z: Optional[float] = None
    shooter_stance: str = "standing"
    target_stance: str = "standing"
    # Called shot / drift (defaults keep RAW CENTER_MASS / Table 1).
    aim_region: str = "CENTER_MASS"
    force_hit_region: Optional[str] = None
    silhouette_id: str = ""
    azimuth_deg: Optional[float] = None
    hr_aim_point: str = "off"
    hr_aim_drift: str = "off"
    hr_aim_drift_sigma: str = "rho"
    hr_aim_drift_bins: str = "geometric"
    hr_stray_rounds: str = "off"


@dataclass
class ShotResult:
    """Result of a shot."""
    hit: bool
    eal: int
    odds: int
    roll: int
    target: 'Character'
    damage_result: Optional[DamageResult] = None
    incapacitation_effect: Optional[IncapacitationEffect] = None
    recovery: Optional[Recovery] = None
    incapacitation_time_phases: Optional[int] = None
    log: Optional[str] = None
    knock_down: Optional[KnockDownEffect] = None
    # "blast" / "shrapnel" for explosion Combat Log; None = ballistic / other
    damage_source: Optional[str] = None
    # Map token that took this result. Empty → knockdown/wounds match by name.
    token_id: str = ""
    stray_candidate: bool = False
    near_band: bool = False
    miss_centroid_m: Optional[list] = None
    aim_point_m: Optional[list] = None


@dataclass
class BurstElevationResult:
    """Result of burst elevation check."""
    hit: bool
    eal: int
    odds: int
    roll: int
    hits: int


@dataclass
class TargetGroup:
    """Group of targets with their parameters."""
    targets: List['Character']
    ranges: List[int]
    exposures: List[TargetExposure]
    shot_params_list: List[ShotParameters]
    is_front_shots: List[bool]


@dataclass
class ExplosiveShotResult:
    """Result of explosive weapon or grenade shot."""
    hit: bool
    eal: int
    odds: int
    roll: int
    scatter_hexes: int = 0
    is_long: bool = True
    scatter_direction: Optional[int] = None
    elevation_failed: bool = False
    off_target: bool = False
    arc_of_fire: float | None = None


@dataclass
class ExplosiveDamageResult:
    """Result of explosive damage to a single target."""
    target: 'Character'
    shrapnel_hits: int
    shrapnel_damage: int
    concussion_damage: int
    total_damage: int
    damage_results: List[DamageResult] = field(default_factory=list)
    incapacitation_effect: Optional[IncapacitationEffect] = None
    recovery: Optional[Recovery] = None
    incapacitation_time_phases: Optional[int] = None
