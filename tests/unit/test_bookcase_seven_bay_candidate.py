"""Digital checks of the shared bookcase candidate for both seven-bay variants.

The two seven-bay orders come from the same 4 340 mm alcove: the whole-millimetre
proposal (4 274 mm frame) and a direct change of the six-bay frame (4 278 mm) to
seven bays. None of these checks replaces a physical trial or a workshop decision.
"""

import hashlib
import json
from pathlib import Path

import pytest
from custombuild_domain.bookcase_fit import trial_groove_fits
from custombuild_domain.cabinet_doors import CATALOGUE_OPENING_MDEG
from custombuild_domain.door_movement import leaf_clearances
from custombuild_domain.enums import PartRole
from custombuild_domain.furniture import FurnitureWorkspace
from custombuild_domain.furniture_engine import build_furniture
from custombuild_domain.models import TRIAL_MIN_REAR_LAND_UM
from custombuild_manufacturing import bookcase_test_results as physical
from custombuild_rules.furniture import evaluate_furniture
from custombuild_worker.furniture_review import build_furniture_review
from pydantic import ValidationError

EXAMPLE = Path("examples/furniture/bookcase-walnut-base-700.json")

# (frame width, dividers) -> distinct finished leaf widths in µm.
SEVEN_BAY_VARIANTS = {
    "whole-mm-4274": ((4_274_000, 6), {586_000}),
    "six-bay-frame-4278": ((4_278_000, 6), {586_571, 586_572}),
}
VARIANTS = pytest.mark.parametrize("variant", sorted(SEVEN_BAY_VARIANTS))
ANGLE_UNCERTAINTY_MDEG = 100  # ±0,1°


def workspace(width_um: int, dividers: int, batch: str | None = None) -> FurnitureWorkspace:
    data = json.loads(EXAMPLE.read_bytes())
    data["design"]["intent"].update(width_um=width_um, divider_count=dividers)
    data["design"]["material"]["batch_id"] = batch
    return FurnitureWorkspace.model_validate(data)


def seven(variant: str, batch: str | None = None):
    (width, dividers), _ = SEVEN_BAY_VARIANTS[variant]
    return build_furniture(workspace(width, dividers, batch).design)


def door_service(result, achieved_mdeg: int, **requirement) -> physical.DoorServiceTest:
    return physical.DoorServiceTest.model_validate(
        dict(
            duty_specification="test",
            required_cycles=1,
            required_screw_capacity_n=1,
            tested_openings=[
                dict(
                    leaf=p.semantic_key,
                    tested_mass_g=p.weight_g,
                    achieved_opening_mdeg=achieved_mdeg,
                    angle_uncertainty_mdeg=ANGLE_UNCERTAINTY_MDEG,
                    minimum_clearance_um=100,
                    clearance_uncertainty_um=1,
                    cycles_completed=1,
                    retained_screw_capacity_n=1,
                )
                for p in result.parts
                if p.role == PartRole.CABINET_FRONT
            ],
            **requirement,
        )
    )


@VARIANTS
def test_seven_bay_variants_have_seven_leaves_of_the_expected_width(variant):
    result = seven(variant)
    fronts = [p for p in result.parts if p.role == PartRole.CABINET_FRONT]
    assert len(fronts) == 7
    assert {p.finished_size.width_um for p in fronts} == SEVEN_BAY_VARIANTS[variant][1]


@VARIANTS
def test_measured_93_degrees_with_uncertainty_does_not_meet_the_catalogue_demand(variant):
    result = seven(variant)
    assert CATALOGUE_OPENING_MDEG == 93_000
    # 93,0° ±0,1° can be 92,9°: the lower bound is below the demand.
    with pytest.raises(ValueError, match="luckprovet"):
        door_service(result, 93_000).require_openings(result.shelving_result)
    # 93,1° ±0,1° is the smallest reading whose lower bound reaches 93,0°.
    door_service(result, 93_100).require_openings(result.shelving_result)
    with pytest.raises(ValueError, match="luckprovet"):
        door_service(result, 93_099).require_openings(result.shelving_result)


@VARIANTS
def test_a_120_degree_demand_exceeds_the_catalogue_angle_even_with_a_source(variant):
    result = seven(variant)
    for source in ({}, {"opening_requirement_source": "Användningskrav 120°"}):
        with pytest.raises(ValidationError):
            door_service(result, 120_000, required_opening_mdeg=120_000, **source)
    # The highest accepted demand is the catalogue angle itself.
    with pytest.raises(ValidationError):
        door_service(result, 120_000, required_opening_mdeg=CATALOGUE_OPENING_MDEG + 1)


@VARIANTS
def test_wood_movement_blocks_both_seven_bay_variants_before_a_trial(variant):
    result = seven(variant)
    rows = leaf_clearances(result.parts, result.shelving_result.spec.parameters)
    assert {r.width_um for r in rows} == SEVEN_BAY_VARIANTS[variant][1]
    # 586 mm leaves allow at most 1,1 percentage points of moisture rise.
    assert {r.maximum_rise_permille for r in rows} == {11}
    assert all(r.clears(11) and not r.clears(12) for r in rows)
    rule = next(
        r
        for r in evaluate_furniture(result)["evaluations"]
        if r["rule_id"] == "CB-DOOR-MOVEMENT-001"
    )
    assert rule["status"] == "BLOCK"


def _lot(along_um: int, trim_um: int) -> physical.TestedMaterialLot:
    return physical.TestedMaterialLot.model_validate(
        dict(
            material_id="solid-walnut",
            material_version="screening-2026.1",
            batch_id="lot",
            usable_formats=[dict(along_grain_um=along_um, across_grain_um=1_000_000)],
            minimum_thickness_um=18_020,
            maximum_thickness_um=18_080,
            uncertainty_um=20,
            trim_allowance_um=trim_um,
        )
    )


@VARIANTS
@pytest.mark.parametrize("trim_um", [1_000, 10_000])
def test_trim_allowance_is_added_at_both_ends_of_the_longest_part(variant, trim_um):
    result = seven(variant, batch="lot")
    parts = tuple(p for p in result.parts if p.role != PartRole.BACK)
    longest = max(p.finished_size.width_um for p in parts)
    assert longest == SEVEN_BAY_VARIANTS[variant][0][0] - 24_000
    _lot(longest + 2 * trim_um, trim_um).require_match(result.spec.material, "Stomme", parts)
    for short in (longest, longest + 2 * trim_um - 1):
        with pytest.raises(ValueError, match="kapmån"):
            _lot(short, trim_um).require_match(result.spec.material, "Stomme", parts)


@VARIANTS
def test_every_trial_groove_keeps_the_rear_land_and_positive_clearances(variant):
    result = seven(variant)
    fits = trial_groove_fits(result.parts, result.joints)
    lands = [f.minimum_rear_land_um for f in fits if f.minimum_rear_land_um is not None]
    assert lands and min(lands) >= TRIAL_MIN_REAR_LAND_UM
    assert all(f.minimum_total_width_clearance_um > 0 for f in fits)
    assert all(f.minimum_bottom_gap_um >= 0 for f in fits)


def _package_sha256(ws: FurnitureWorkspace) -> str:
    return hashlib.sha256(build_furniture_review(ws)).hexdigest()


def test_restoring_the_six_bay_order_reproduces_its_review_package_exactly():
    six = workspace(4_278_000, 5)
    before = _package_sha256(six)
    for variant in sorted(SEVEN_BAY_VARIANTS):
        (width, dividers), _ = SEVEN_BAY_VARIANTS[variant]
        assert _package_sha256(workspace(width, dividers)) != before
    restored = workspace(4_278_000, 5)
    assert restored.design == six.design
    assert _package_sha256(restored) == before
