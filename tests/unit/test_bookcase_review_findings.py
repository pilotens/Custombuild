"""Regression tests for the independent bookcase review of 16 December 2026."""

import csv
import io
import json
from collections import Counter
from pathlib import Path

import pytest
from custombuild_domain.bookcase_fit import trial_groove_fits
from custombuild_domain.door_movement import leaf_clearances, swelling_um
from custombuild_domain.enums import PartRole
from custombuild_domain.furniture import FurnitureWorkspace
from custombuild_domain.furniture_engine import build_furniture
from custombuild_manufacturing import bookcase_test_results as physical
from custombuild_manufacturing.adapters import adapt_design_result
from custombuild_manufacturing.bookcase_cut_list import bookcase_cut_list
from custombuild_rules.furniture import evaluate_furniture
from pydantic import ValidationError

EXAMPLE = Path("examples/furniture/bookcase-walnut-base-700.json")


def order(width_um=4_278_000, dividers=5, batch=None):
    data = json.loads(EXAMPLE.read_bytes())
    data["design"]["intent"].update(width_um=width_um, divider_count=dividers)
    data["design"]["installation"] = None
    data["design"]["material"]["batch_id"] = batch
    return build_furniture(FurnitureWorkspace.model_validate(data).design)


def movement(**changes):
    values = dict(
        use_min_permille=65,
        use_max_permille=115,
        tested_dry_permille=60,
        tested_wet_permille=120,
        moisture_uncertainty_permille=2,
        minimum_remaining_movement_um=100,
        clearance_uncertainty_um=10,
    )
    return physical.WoodMovementTest.model_validate({**values, **changes})


# 586, 688 and the hinge's 800 mm limit; expected values follow from width x 0.00274.
@pytest.mark.parametrize(
    ("width", "dividers", "leaf", "per_point", "rise"),
    [
        (4_274_000, 6, 586_000, 1_606, 11),
        (4_278_000, 5, 688_000, 1_886, 9),
        (840_000, 0, 800_000, 2_192, 8),
    ],
)
def test_leaf_swelling_limits_the_moisture_rise(width, dividers, leaf, per_point, rise):
    result = order(width, dividers)
    rows = leaf_clearances(result.parts, result.shelving_result.spec.parameters)
    assert {(r.width_um, r.free_reveal_um) for r in rows} == {(leaf, 2_000)}
    assert swelling_um(leaf, 10) == per_point
    assert {r.maximum_rise_permille for r in rows} == {rise}
    assert rows[0].clears(rise) and not rows[0].clears(rise + 1)
    rule = next(
        r
        for r in evaluate_furniture(result)["evaluations"]
        if r["rule_id"] == "CB-DOOR-MOVEMENT-001"
    )
    # The preview API only accepts scalar rule values.
    assert all(isinstance(v, int | float | str) for v in rule["values"].values())
    assert rule["status"] == "BLOCK" and rule["values"]["maximum_rise_points"] == rise / 10


def test_moisture_profile_must_leave_every_leaf_a_positive_reveal():
    shelving = order().shelving_result
    # No fitting record means fitted at the driest use condition: five points of rise.
    with pytest.raises(ValueError, match="luckan kan svälla"):
        movement().require_leaf_clearance(shelving)
    # At 9 permille 1.697 mm of 1.800 is consumed. The old 10 no longer fits.
    movement(leaf_fitted_permille=108, clearance_uncertainty_um=10).require_leaf_clearance(shelving)
    for fitted in (107, 106):
        with pytest.raises(ValueError, match="cabinet-front-0"):
            movement(leaf_fitted_permille=fitted).require_leaf_clearance(shelving)
    with pytest.raises(ValueError, match="cabinet-front-0"):
        movement(
            leaf_fitted_permille=108,
            minimum_remaining_movement_um=200,
            clearance_uncertainty_um=103,
        ).require_leaf_clearance(shelving)


def test_open_bookcase_has_no_leaf_movement_rule():
    data = json.loads(EXAMPLE.read_bytes())
    del data["design"]["intent"]["base_doors"]
    result = build_furniture(FurnitureWorkspace.model_validate(data).design)
    assert "CB-DOOR-MOVEMENT-001" not in {
        r["rule_id"] for r in evaluate_furniture(result)["evaluations"]
    }


def door_service(result, angle, uncertainty, **requirement):
    return physical.DoorServiceTest.model_validate(
        dict(
            duty_specification="test",
            required_cycles=1,
            required_screw_capacity_n=1,
            tested_openings=[
                dict(
                    leaf=p.semantic_key,
                    tested_mass_g=p.weight_g,
                    achieved_opening_mdeg=angle,
                    angle_uncertainty_mdeg=uncertainty,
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


def test_opening_demand_is_catalogue_angle_until_a_sourced_demand_exists():
    result = order()
    shelving = result.shelving_result
    with pytest.raises(ValueError, match="luckprovet"):
        door_service(result, 93_000, 100).require_openings(shelving)
    door_service(result, 93_100, 100).require_openings(shelving)
    with pytest.raises(ValidationError, match="spårbar källa"):
        door_service(result, 93_000, 100, required_opening_mdeg=90_000)
    with pytest.raises(ValidationError, match="spårbar källa"):
        door_service(
            result, 93_000, 100, required_opening_mdeg=90_000, opening_requirement_source=" "
        )
    sourced = dict(required_opening_mdeg=90_000, opening_requirement_source="Spec A")
    door_service(result, 93_000, 100, **sourced).require_openings(shelving)
    with pytest.raises(ValueError, match="luckprovet"):
        door_service(result, 90_099, 100, **sourced).require_openings(shelving)
    with pytest.raises(ValidationError):
        door_service(result, 93_000, 0, **sourced)
    with pytest.raises(ValidationError):
        door_service(result, 94_000, 100, required_opening_mdeg=93_001)


def lot(along, trim):
    return physical.TestedMaterialLot.model_validate(
        dict(
            material_id="solid-walnut",
            material_version="screening-2026.1",
            batch_id="lot",
            usable_formats=[dict(along_grain_um=along, across_grain_um=1_000_000)],
            minimum_thickness_um=18_020,
            maximum_thickness_um=18_080,
            uncertainty_um=20,
            trim_allowance_um=trim,
        )
    )


def test_blank_as_long_as_the_finished_part_is_refused():
    result = order(batch="lot")
    parts = tuple(p for p in result.parts if p.role != PartRole.BACK)
    assert max(p.finished_size.width_um for p in parts) == 4_254_000
    for along in (4_254_000, 4_256_000, 4_273_999):
        with pytest.raises(ValueError, match="kapmån"):
            lot(along, 10_000).require_match(result.spec.material, "Stomme", parts)
    lot(4_274_000, 10_000).require_match(result.spec.material, "Stomme", parts)
    for missing in (0, None):
        with pytest.raises(ValidationError):
            lot(4_274_000, missing)


def test_same_part_id_is_told_apart_by_revision_hash_and_grain():
    six, seven = order(), order(4_274_000, 6)
    lists = [
        {
            row["part_name"]: row
            for row in csv.DictReader(
                io.StringIO(bookcase_cut_list(r, adapt_design_result(r).parts).decode())
            )
        }
        for r in (six, seven)
    ]
    a, b = (rows["cabinet-front-2"] for rows in lists)
    assert a["part_id"] == b["part_id"]
    assert (a["finished_width_mm"], b["finished_width_mm"]) == ("688", "586")
    assert (a["design_hash"], b["design_hash"]) == (six.design_hash, seven.design_hash)
    assert a["design_hash"] != b["design_hash"]
    assert (a["grain_direction"], lists[0]["top"]["grain_direction"]) == ("Y", "X")
    assert {r["blank_status"] for r in lists[0].values()} == {"KAPMAN_EJ_ANGIVEN"}
    assert {r["minimum_blank_width_mm"] for r in lists[0].values()} == {""}

    assert all(not r["raw_width_mm"] and not r["raw_height_mm"] for r in lists[0].values())


@pytest.mark.parametrize(
    "values",
    [
        dict(
            use_min_permille=170,
            use_max_permille=200,
            tested_dry_permille=160,
            tested_wet_permille=210,
            leaf_fitted_permille=200,
        ),
        dict(use_min_permille=55, tested_dry_permille=50, leaf_fitted_permille=112),
        dict(leaf_fitted_permille=170),
        dict(leaf_fitted_permille=117),  # upper fitted bound 119 exceeds covered 118
        dict(leaf_fitted_permille=63),  # lower fitted bound 61 below covered 62
        dict(leaf_fitted_permille=140, tested_wet_permille=150),
    ],
)
def test_leaf_moisture_must_be_inside_model_and_test(values):
    with pytest.raises(ValueError, match="Fuktprovet"):
        movement(**values).require_leaf_clearance(order().shelving_result)


def test_door_cycle_rejects_impossible_sweeps_including_measurement_uncertainty():
    result = order()
    with pytest.raises(ValidationError):
        door_service(result, 365_000, 100)
    with pytest.raises(ValueError, match="luckprovet"):
        door_service(result, 180_000, 100).require_openings(result.shelving_result)


def test_six_door_weight_includes_twelve_hinges_and_plates():
    bookcase = order().shelving_result
    grams = bookcase.total_weight_g + 25 * len(bookcase.trial_angles) + 12 * (160 + 94)
    p = bookcase.spec.parameters
    assert bookcase.minimum_retention_shear_load_n == (
        (grams * 981 + 99_999) // 100_000 + p.shelf_count * p.shelf_load_n
    )


def test_stopped_slots_leave_wood_at_both_sides_of_every_divider():
    result = order()
    assert {p.finished_size.depth_um for p in result.parts if p.role == PartRole.SHELF} == {234_000}
    fits = trial_groove_fits(result.parts, result.joints)
    lands = [f for f in fits if f.minimum_rear_land_um is not None]
    assert Counter(f.minimum_rear_land_um for f in lands) == {3_950: 50, 4_200: 10}

    # Keep the insertion gap and dado dimensions unchanged. Alter the actual R
    # to consume exactly the remaining margin, then exceed it by a micrometre.
    target = next(f for f in lands if f.minimum_rear_land_um == 3_950)

    def fitted(radius):
        def modify(part):
            features = tuple(
                feature.model_copy(
                    update={
                        "dimensions": feature.dimensions.model_copy(update={"radius_um": radius})
                    }
                )
                if feature.feature_id == target.groove_id
                else feature
                for feature in part.features
            )
            return part.model_copy(update={"features": features})

        return trial_groove_fits(tuple(map(modify, result.parts)), result.joints)

    assert (
        next(f for f in fitted(3_950) if f.groove_id == target.groove_id).minimum_rear_land_um
        == 3_000
    )
    with pytest.raises(ValueError, match="hörnavlastning och ryggspår"):
        fitted(3_951)
