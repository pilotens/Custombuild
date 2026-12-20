"""Cross-grain movement of the inset solid-walnut leaves, in integer micrometres.

The leaf's grain is vertical, so its whole width moves with moisture content while
the opening between the uprights is set by long-grain parts. The hinge holds one
edge. Nearly all of the swelling is therefore taken from the free-side reveal.
"""

from dataclasses import dataclass

from .cabinet_doors import door_mounts
from .enums import GrainDirection, PartRole
from .models import TRIAL_EDGE_TOLERANCE_UM, BookcaseParameters, PartInstance

# USDA Wood Handbook FPL-GTR-190, table 13-5, American black walnut. Change per
# percentage point of moisture content is 0.00190 radially and 0.00274 tangentially,
# valid at 6-14 %. Stored per million and per 0.1 percentage point (permille).
RADIAL_PPM_PER_PERMILLE = 190
TANGENTIAL_PPM_PER_PERMILLE = 274
MOVEMENT_SOURCE = "USDA Wood Handbook FPL-GTR-190, tabell 13-5"


def swelling_um(width_um: int, permille: int, *, ppm: int = TANGENTIAL_PPM_PER_PERMILLE) -> int:
    """Free width increase, rounded up. The default is the less favourable direction."""
    return (width_um * ppm * permille + 999_999) // 1_000_000


@dataclass(frozen=True)
class LeafClearance:
    leaf: str
    width_um: int
    free_reveal_um: int

    @property
    def usable_reveal_um(self) -> int:
        # Reserve one contour tolerance each for leaf width and the closing edge
        # of the opening. The installed reveal still needs a measured sweep test.
        return self.free_reveal_um - 2 * TRIAL_EDGE_TOLERANCE_UM

    def clears(self, rise_permille: int) -> bool:
        return swelling_um(self.width_um, rise_permille) < self.usable_reveal_um

    @property
    def maximum_rise_permille(self) -> int:
        """Largest whole 0.1 percentage point that still leaves a positive reveal."""
        rise = 0
        while self.clears(rise + 1):
            rise += 1
        return rise


def leaf_clearances(
    parts: tuple[PartInstance, ...], p: BookcaseParameters
) -> tuple[LeafClearance, ...]:
    by_key = {part.semantic_key: part for part in parts if part.role != PartRole.CABINET_FRONT}
    rows = []
    for mount in door_mounts(parts, p):
        door = mount.door
        if door.grain_direction != GrainDirection.Z:
            raise ValueError("Luckans fiberriktning måste vara stående i rörelseberäkningen.")
        index = door.instance_index
        last = index == p.vertical_divider_count
        right = by_key["right-side" if last else f"base-side-{index + 1}"]
        free_edge = door.placement.x_um + door.finished_size.width_um
        rows.append(
            LeafClearance(
                door.semantic_key,
                door.finished_size.width_um,
                right.placement.x_um - free_edge,
            )
        )
    return tuple(rows)
