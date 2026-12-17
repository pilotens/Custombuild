"""Order-bound bookcase cut list: revision, grain and the workshop's own cutting allowance."""

import csv
import io
from collections.abc import Iterable

from custombuild_domain.enums import PartRole
from custombuild_domain.furniture_engine import FurnitureResult

from .bookcase_test_results import BookcaseTestResults
from .exporters import cut_list_csv
from .model import PartSpec, um_to_mm

# Neither raw_* nor minimum_blank_* is a purchasing dimension without an allowance.
# The separate intent document keeps pre-trim geometry for the CAD coordinate system.
ALLOWANCE_MISSING = "KAPMAN_EJ_ANGIVEN"
ALLOWANCE_INCLUDED = "MINSTA_AMNE_INKL_KAPMAN"
ORDER_COLUMNS = (
    "part_name",
    "revision",
    "design_hash",
    "grain_direction",
    "trim_allowance_per_edge_mm",
    "minimum_blank_width_mm",
    "minimum_blank_height_mm",
    "blank_status",
)


def bookcase_cut_list(
    result: FurnitureResult,
    parts: Iterable[PartSpec],
    tested: BookcaseTestResults | None = None,
) -> bytes:
    adapted = tuple(parts)
    rows = csv.DictReader(io.StringIO(cut_list_csv(adapted).decode("utf-8")))
    assert rows.fieldnames is not None
    specs = {part.part_id: part for part in adapted}
    sources = {part.part_id: part for part in result.parts}
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=[*rows.fieldnames, *ORDER_COLUMNS], lineterminator="\n")
    writer.writeheader()
    for row in rows:
        spec, source = specs[row["part_id"]], sources[row["part_id"]]
        blank = {"blank_status": ALLOWANCE_MISSING}
        if tested is not None:
            lot = tested.back_lot if source.role == PartRole.BACK else tested.carcass_lot
            trim = lot.trim_allowance_um
            blank = {
                "trim_allowance_per_edge_mm": um_to_mm(trim),
                "minimum_blank_width_mm": um_to_mm(spec.blank_width_um + 2 * trim),
                "minimum_blank_height_mm": um_to_mm(spec.blank_height_um + 2 * trim),
                "blank_status": ALLOWANCE_INCLUDED,
            }
        writer.writerow(
            {
                **row,
                "raw_width_mm": blank.get("minimum_blank_width_mm", ""),
                "raw_height_mm": blank.get("minimum_blank_height_mm", ""),
                "part_name": source.semantic_key,
                "revision": result.spec.revision,
                "design_hash": result.design_hash,
                "grain_direction": spec.grain_direction,
                **blank,
            }
        )
    return out.getvalue().encode("utf-8")
