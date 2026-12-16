"""Map AdvancedHitLocation members onto called-shot aim regions."""

from __future__ import annotations

from phoenix_command.models.enums import AdvancedHitLocation, TargetExposure

AIM_REGIONS = ("HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS")
STRETCHED = frozenset({"TORSO_GLANCE", "SPINE", "SPINE_SIDE"})
UNSIDED_ARMS = frozenset(
    {
        "ARM_FLESH_OFF_SIDE",
        "ARM_FLESH_SHOT_SIDE",
        "ARM_BONE_OFF_SIDE",
        "ARM_BONE_SHOT_SIDE",
        "SHOULDER_SOCKET_LUNG_SIDE",
        "SHOULDER_SOCKET_SPINE_SIDE",
    }
)
_SKIP = frozenset({"MISS", "BLAST_DAMAGE"})
_WEAPON = frozenset({"WEAPON_CRITICAL", "HAND_WEAPON_CRITICAL"})
_HEAD = (
    "HEAD_",
    "SKULL",
    "FOREHEAD",
    "EYE",
    "MOUTH",
    "JAW",
    "NECK",
    "BASE_OF_SKULL",
)
_CHEST = ("BASE_OF_NECK", "LUNG", "HEART")
_ABDOMEN = (
    "LIVER",
    "STOMACH",
    "INTESTINES",
    "PELVIS",
    "KIDNEY",
    "SPLEEN",
)
_ARM = ("SHOULDER", "ARM_", "ELBOW", "FOREARM", "HAND")
_LEG = ("HIP", "LEG_", "THIGH", "KNEE", "SHIN", "FOOT")


def _arm_side(name: str) -> frozenset[str]:
    if name in UNSIDED_ARMS or name.endswith("_OFF_SIDE") or name.endswith("_SHOT_SIDE"):
        return frozenset({"ARM_L", "ARM_R"})
    if name.endswith("_LEFT") or "_LEFT" in name:
        return frozenset({"ARM_L"})
    if name.endswith("_RIGHT") or "_RIGHT" in name:
        return frozenset({"ARM_R"})
    return frozenset({"ARM_L", "ARM_R"})


def location_regions(location: AdvancedHitLocation) -> frozenset[str]:
    """Return aim regions for a Table 1 location.

    Stretched torso hits belong to both CHEST and ABDOMEN. Unsided arm hits
    (oblique OFF/SHOT side) belong to both ARM_L and ARM_R.
    """
    name = location.name
    if name in _SKIP:
        return frozenset()
    if name in STRETCHED:
        return frozenset({"CHEST", "ABDOMEN"})
    if name in _WEAPON:
        return frozenset({"WEAPON"})
    # HAND_* before HEAD/CHEST so HAND_BASE_OF_NECK stays an arm hit.
    if name.startswith(_ARM) or name.startswith("HAND"):
        return _arm_side(name)
    if name.startswith(_HEAD):
        return frozenset({"HEAD"})
    if name.startswith(_CHEST) or name.startswith("LUNG") or name.startswith("HEART"):
        return frozenset({"CHEST"})
    if name.startswith(_ABDOMEN):
        return frozenset({"ABDOMEN"})
    if name.startswith(_LEG):
        return frozenset({"LEGS"})
    return frozenset()


def location_in_region(location: AdvancedHitLocation, region: str) -> bool:
    regions = location_regions(location)
    if region in {"ARM", "ARM_L", "ARM_R"}:
        if region == "ARM":
            return bool(regions & {"ARM_L", "ARM_R"})
        return region in regions or (
            bool(regions & {"ARM_L", "ARM_R"}) and location.name in UNSIDED_ARMS
        )
    if region == "WEAPON":
        return "WEAPON" in regions
    return region in regions


def part_size_row(region: str) -> TargetExposure:
    if region == "HEAD":
        return TargetExposure.HEAD
    if region in {"CHEST", "ABDOMEN"}:
        return TargetExposure.BODY
    if region in {"ARM", "ARM_L", "ARM_R"}:
        return TargetExposure.ARMS
    if region == "LEGS":
        return TargetExposure.LEGS
    raise ValueError(f"unknown aim region {region!r}")


def table_aim_key(region: str) -> str:
    """Drift tables store one ARM cell; called ARM_L/ARM_R share it."""
    if region in {"ARM_L", "ARM_R", "ARM"}:
        return "ARM"
    return region
