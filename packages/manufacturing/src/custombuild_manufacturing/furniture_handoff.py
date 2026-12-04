"""Measurable workshop requirements for every generated furniture family."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import Any

from custombuild_domain.bookcase_fit import trial_groove_fits
from custombuild_domain.cabinet_doors import MAX_DOOR_WIDTH_UM, MIN_DOOR_THICKNESS_UM
from custombuild_domain.enums import PartRole
from custombuild_domain.furniture import ShelvingIntent
from custombuild_domain.furniture_dimensions import review_furniture_dimensions
from custombuild_domain.furniture_engine import FurnitureResult
from custombuild_domain.models import TRIAL_EDGE_TOLERANCE_UM, TRIAL_FACE_TOLERANCE_UM
from custombuild_domain.rear_coverage import rear_openings

from .adapters import adapt_design_result
from .furniture_faces import drawing_faces
from .model import FeatureKind

HANDOFF_VERSION = "furniture-workshop-handoff-1.2.0"


def furniture_stock_requirements(result: FurnitureResult) -> list[dict[str, Any]]:
    """Necessary raw-blank format bounds, not a nesting yield or order quantity."""
    domain_parts = {part.part_id: part for part in result.parts}
    grouped: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for part in adapt_design_result(result).parts:
        width = part.raw_width_um or part.width_um
        height = part.raw_height_um or part.height_um
        directional = part.grain_direction != "NONE"
        along = width if part.grain_direction == "X" else height
        across = height if part.grain_direction == "X" else width
        source = domain_parts[part.part_id]
        grouped[(source.material_id, source.material_version, source.actual_thickness_um)].append(
            {
                "part_id": part.part_id,
                "semantic_key": source.semantic_key,
                "raw_width_um": width,
                "raw_height_um": height,
                "grain_direction": part.grain_direction,
                "along_grain_um": along if directional else None,
                "across_grain_um": across if directional else None,
            }
        )
    return [
        {
            "material_id": material,
            "material_version": version,
            "measured_thickness_um": thickness,
            "part_count": len(parts),
            "raw_area_um2": sum(p["raw_width_um"] * p["raw_height_um"] for p in parts),
            "minimum_long_edge_um": max(max(p["raw_width_um"], p["raw_height_um"]) for p in parts),
            "minimum_short_edge_um": max(min(p["raw_width_um"], p["raw_height_um"]) for p in parts),
            "minimum_along_grain_um": max((p["along_grain_um"] or 0 for p in parts), default=0),
            "minimum_across_grain_um": max((p["across_grain_um"] or 0 for p in parts), default=0),
            "parts": sorted(parts, key=lambda p: p["semantic_key"]),
        }
        for (material, version, thickness), parts in sorted(grouped.items())
    ]


def furniture_workshop_handoff(result: FurnitureResult) -> dict[str, Any]:
    hardware = result.hardware_profile
    intent = result.spec.intent
    if hardware:
        hardware_requirements = list(hardware.required_evidence)
    elif isinstance(intent, ShelvingIntent) and intent.base_doors:
        hardware_requirements = [
            "hinge_and_plate_fit_in_actual_stock",
            "door_opening_clearance_with_neighbour_and_wall",
            "screw_withdrawal_in_actual_walnut",
            "loaded_door_cycles_and_moisture_movement",
        ]
    elif intent.family in {"dining_table", "chair"}:
        hardware_requirements = [
            "screw_and_pilot_fit_in_actual_stock",
            "fastener_withdrawal_and_racking_test",
            "assembled_stability",
        ]
    else:
        hardware_requirements = []
    return {
        "schema_version": "custombuild.furniture-workshop-handoff.v1",
        "version": HANDOFF_VERSION,
        "design_hash": result.design_hash,
        "family": result.spec.intent.family,
        "dimensions": review_furniture_dimensions(result.spec, result.shelving_result),
        "stock_requirements": furniture_stock_requirements(result),
        "rear_openings": (
            [o.model_dump(mode="json") for o in rear_openings(result.shelving_result)]
            if result.shelving_result
            else []
        ),
        "shelf_load": {
            "basis": intent.shelf_load_basis,
            "total_row_load_n": intent.resolved_shelf_load_n,
            "load_per_metre_n": intent.shelf_load_per_metre_n
            if intent.shelf_load_basis == "per_metre"
            else None,
            "width_um": intent.width_um,
        }
        if isinstance(intent, ShelvingIntent)
        else None,
        "hardware_requirements": hardware_requirements,
        "required_workshop_inputs": [
            "material_batches_and_actual_thickness",
            "available_stock_formats_and_grain",
            *(
                []
                if isinstance(intent, ShelvingIntent)
                else [
                    "machine_axes_work_area_and_controller",
                    "tools_holders_and_reach",
                    "workholding_and_face_registration",
                    "postprocessor_and_simulation",
                ]
            ),
            "qualified_adhesive_free_retention",
            "physical_joint_coupon_and_first_article_measurements",
            *(
                ["timber_moisture_content", "cross_grain_movement_and_fixings"]
                if result.spec.material.material_id == "solid-walnut"
                else []
            ),
        ],
        "scope": "Raw-blank dimensions exclude sheet margins, tool clearance and nesting waste. "
        "Area is not an order quantity. Oversized parts require a different stock/setup or an "
        "explicitly redesigned and validated modular assembly; never an automatic splice.",
        "production_qualified": False,
        "physical_cutting_authorized": False,
    }


def furniture_first_article_checks(result: FurnitureResult) -> bytes:
    """An unfilled measurement worksheet, not a manufactured or approved result."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    bookcase = isinstance(result.spec.intent, ShelvingIntent)
    extra_columns = (
        ("revision", "model_min", "model_max", "measurement_uncertainty") if bookcase else ()
    )
    writer.writerow(
        (
            "design_hash",
            "part_id",
            "part_name",
            "feature_id",
            "side",
            "origin_semantics",
            "check",
            "expected",
            "unit",
            "model_tolerance",
            "agreed_tolerance",
            "measured",
            "result",
            "inspector",
            "notes",
            *extra_columns,
        )
    )
    names = {part.part_id: part.semantic_key for part in result.parts}

    def mm_text(value: int | None) -> str:
        return "" if value is None else f"{value / 1_000:.3f}"

    def row(
        part_id: str,
        feature_id: str,
        check: str,
        value: int,
        tolerance: int | None = None,
        *,
        unit: str = "mm",
        side: str = "",
        origin_semantics: str = "",
        minimum_um: int | None = None,
        maximum_um: int | None = None,
    ) -> None:
        evidence: tuple[object, ...] = ()
        symmetric_tolerance = mm_text(tolerance) if tolerance else ""
        if bookcase:
            lower, upper = mm_text(minimum_um), mm_text(maximum_um)
            if unit == "count":
                lower = upper = str(value)
            elif origin_semantics == "LOWER_ACCEPTANCE_LIMIT":
                lower = mm_text(value)
            elif tolerance is not None and tolerance > 0:
                low, high = value - tolerance, value + tolerance
                if minimum_um is not None and low < minimum_um:
                    low, symmetric_tolerance = minimum_um, ""
                if maximum_um is not None and high > maximum_um:
                    high, symmetric_tolerance = maximum_um, ""
                lower, upper = mm_text(low), mm_text(high)
            evidence = (result.spec.revision, lower, upper, "")
        writer.writerow(
            (
                result.design_hash,
                part_id,
                names[part_id],
                feature_id,
                side,
                origin_semantics,
                check,
                str(value) if unit == "count" else mm_text(value),
                unit,
                symmetric_tolerance,
                "",
                "",
                "",
                "",
                "",
                *evidence,
            )
        )

    sources = {p.part_id: p for p in result.parts}
    for part in adapt_design_result(result).parts:
        source = sources[part.part_id]
        hinge_leaf = (
            isinstance(result.spec.intent, ShelvingIntent)
            and result.spec.intent.base_doors
            and source.role == PartRole.CABINET_FRONT
        )
        row(
            part.part_id,
            "",
            "finished_local_U",
            part.width_um,
            source.profile_tolerance_um,
            maximum_um=MAX_DOOR_WIDTH_UM if hinge_leaf else None,
        )
        row(part.part_id, "", "finished_local_V", part.height_um, source.profile_tolerance_um)
        row(
            part.part_id,
            "",
            "actual_thickness",
            part.thickness_um,
            source.stock_tolerance_um,
            minimum_um=MIN_DOOR_THICKNESS_UM if hinge_leaf else None,
        )
        for view in drawing_faces(sources[part.part_id], part):
            for feature in view.part.features:
                if feature.side != view.side:
                    continue
                semantics = (
                    "FIRST_CENTRE"
                    if feature.kind in {FeatureKind.DRILL, FeatureKind.DRILL_PATTERN}
                    else "LOWER_LEFT"
                )
                row(
                    part.part_id,
                    feature.feature_id,
                    "pattern_count",
                    feature.pattern_count,
                    unit="count",
                    side=view.name,
                    origin_semantics=semantics,
                )
                for check, value in (("origin_U", feature.x_um), ("origin_V", feature.y_um)):
                    row(
                        part.part_id,
                        feature.feature_id,
                        check,
                        value,
                        feature.tolerance_um,
                        side=view.name,
                        origin_semantics=semantics,
                    )
                for field in (
                    "diameter_um",
                    "depth_um",
                    "width_um",
                    "length_um",
                    "radius_um",
                    "pitch_um",
                ):
                    value = getattr(feature, field)
                    if (
                        field == "depth_um"
                        and bookcase
                        and feature.through
                        and feature.kind in {FeatureKind.DRILL, FeatureKind.DRILL_PATTERN}
                    ):
                        # The exit must actually open. Nominal depth and stock
                        # thickness can both meet tolerance while leaving a membrane.
                        row(
                            part.part_id,
                            feature.feature_id,
                            "open_through_holes",
                            feature.pattern_count,
                            unit="count",
                            side=view.name,
                            origin_semantics="OPEN_AT_OPPOSITE_FACE",
                        )
                        continue
                    if value is not None:
                        row(
                            part.part_id,
                            feature.feature_id,
                            field.removesuffix("_um"),
                            value,
                            feature.tolerance_um,
                            side=view.name,
                            origin_semantics=semantics,
                        )
    if result.trial_angles:
        for fit in trial_groove_fits(result.parts, result.joints):
            axis = fit.normal_axis.upper()
            if fit.minimum_front_stop_gap_um is not None:
                mate = sources[fit.inserted_part_id]
                row(
                    fit.inserted_part_id,
                    "",
                    f"front_alignment_Y_{fit.joint_id}",
                    mate.placement.y_um,
                    TRIAL_FACE_TOLERANCE_UM,
                    origin_semantics="INSTALLED_FRONT_DATUM",
                )
                row(
                    fit.host_id,
                    fit.groove_id,
                    "front_entry_stop_gap_minimum",
                    fit.minimum_front_stop_gap_um,
                    origin_semantics="LOWER_ACCEPTANCE_LIMIT",
                )
            row(
                fit.host_id,
                fit.groove_id,
                f"entry_face_{axis}",
                fit.entry_face_world_um,
                TRIAL_FACE_TOLERANCE_UM,
                origin_semantics="INSTALLED_WORLD_DATUM",
            )
            row(
                fit.inserted_part_id,
                "",
                f"inserted_edge_{axis}_{fit.joint_id}",
                fit.inserted_end_world_um,
                TRIAL_EDGE_TOLERANCE_UM,
                origin_semantics="INSTALLED_WORLD_DATUM",
            )
            row(
                fit.host_id,
                fit.groove_id,
                "assembled_bottom_gap_minimum",
                fit.minimum_bottom_gap_um,
                origin_semantics="LOWER_ACCEPTANCE_LIMIT",
            )
    return output.getvalue().encode("utf-8-sig")
