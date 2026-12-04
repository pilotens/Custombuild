from pathlib import Path

from custombuild_domain import BackPanelType, build_bookcase
from custombuild_domain.furniture import FurnitureWorkspace
from custombuild_domain.furniture_engine import build_furniture
from custombuild_domain.rear_coverage import ReferenceConstruction, reference_discrepancies
from custombuild_domain.reference_posts import ReferencePost
from custombuild_manufacturing.part_inspection import inspect_part

from tests.unit.test_domain_engine import make_spec


def test_short_back_on_one_bay_is_reported_as_partial_instead_of_full():
    original = build_bookcase(
        make_spec(vertical_divider_count=1, back_panel=BackPanelType.INSET_GROOVE)
    )
    back = next(p for p in original.parts if p.semantic_key == "back-b0")
    shelf = next(p for p in original.parts if p.semantic_key == "shelf-r0-b0")
    # A regression fixture keeps only the upper 200 mm of the first rear field.
    height = 200_000
    shortened = back.model_copy(
        update={
            "placement": back.placement.model_copy(
                update={
                    "z_um": back.placement.z_um + back.finished_size.height_um - height,
                }
            ),
            "finished_size": back.finished_size.model_copy(update={"height_um": height}),
        }
    )
    broken = original.model_copy(
        update={
            "parts": tuple(shortened if p.part_id == back.part_id else p for p in original.parts)
        }
    )
    requirements = ReferenceConstruction(
        uprights="panels", back="all_openings", shelves="per_bay", material="birch-plywood"
    )
    review = inspect_part(broken, shelf, requirements)
    assert [(o.bay, o.state) for o in review.rear_openings] == [(1, "partial"), (2, "covered")]
    partial = next(o for o in review.reference_objects if o.key == "back-upper-1")
    assert partial.state == "different" and partial.compared_parts == (back.part_id,)
    assert (
        next(o for o in review.reference_objects if o.key == "back-upper-2").state == "represented"
    )
    restored = inspect_part(original, shelf, requirements)
    assert all(o.state == "covered" for o in restored.rear_openings)
    assert restored.sheet_sha256 != review.sheet_sha256


def test_drawer_side_links_its_own_three_runner_fixings_and_distinguishes_the_other_drawer():
    workspace = FurnitureWorkspace.model_validate(
        {
            "design": {
                "intent": {"family": "chest_of_drawers", "drawer_count": 2},
                "hardware": {"catalog_id": "hettich-ka4532-9114275"},
            }
        }
    )
    model = build_furniture(workspace.design)
    side = next(p for p in model.parts if p.semantic_key == "drawer-1-left")
    sheet = inspect_part(model, side)
    runner = next(h for h in sheet.hardware if h.sku == "wood-screw-4x14-runner")
    assert runner.quantity == len(set(runner.feature_ids)) == 3
    hole_ids = {h.feature_id for drawing in sheet.drawings for h in drawing.holes}
    assert set(runner.feature_ids) <= hole_ids
    assert sheet.runner is not None and sheet.runner.catalog_id == "hettich-ka4532-9114275"
    assert sheet.removal.affected_moving_groups == ("drawer-1",)
    assert not sheet.physical_cutting_authorized


def test_wall_register_names_the_open_base_mismatched_posts_and_unretained_surface():
    result = build_bookcase(
        make_spec(
            vertical_divider_count=1,
            base_cabinet_count=2,
            base_cabinet_height_um=650_000,
            base_cabinet_depth_um=320_000,
            back_panel=BackPanelType.INSET_GROOVE,
        )
    )
    left = next(p for p in result.parts if p.semantic_key == "left-side")
    round_post = ReferencePost(
        key="ref-post-1",
        name="Ändstöd",
        shape="round",
        width_um=18_000,
        depth_um=18_000,
        height_um=300_000,
        x_um=0,
        y_um=-18_000,
        z_um=150_000,
    )
    req = ReferenceConstruction(
        uprights="separate_posts",
        shelves="continuous",
        back="all_openings",
        material="solid-walnut",
        unresolved_detail="Gångjärn okända.",
        posts=(round_post,),
    )
    sheet = inspect_part(result, left, req)
    records = {o.key: o for o in sheet.reference_objects}
    assert records["ref-post-1"].touching == (left.part_id,)
    assert not records["ref-post-1"].overlapping
    assert records["carcass-material"].state == "different"
    assert records["support-left-side"].state == "different"
    assert records["shelf-r0"].state == "different" and len(records["shelf-r0"].compared_parts) == 2
    assert records["back-base-1"].state == records["back-base-2"].state == "different"
    assert records["back-upper-1"].state == records["back-upper-2"].state == "represented"
    assert records["unmodeled-detail"].state == "different"
    reasons = reference_discrepancies(req, result)
    assert len(reasons) == sum(o.state != "represented" for o in records.values())
    matched = ReferenceConstruction(
        uprights="panels", shelves="per_bay", back="upper_only", material="birch-plywood"
    )
    assert reference_discrepancies(matched, result) == []


def test_walnut_shelf_inspection_lists_trial_brackets_and_the_selected_part_pilot_holes():
    path = Path("examples/furniture/bookcase-walnut-base-700.json")
    model = build_furniture(FurnitureWorkspace.model_validate_json(path.read_bytes()).design)
    board = next(part for part in model.parts if part.semantic_key == "shelf-r0-b2")
    sheet = inspect_part(model, board)

    trial_angles = tuple(
        angle for angle in model.trial_angles if angle.horizontal_id == board.part_id
    )
    assert len(trial_angles) == 2
    assert {mate.semantic_key for mate in sheet.mates} == {"divider-1", "divider-2"}
    assert {mate.joint.joint_id for mate in sheet.mates} == {a.joint_id for a in trial_angles}
    pilot_ids = {a.horizontal_hole for a in trial_angles}
    assert pilot_ids <= {hole.feature_id for view in sheet.drawings for hole in view.holes}

    hardware = {entry.sku: entry for entry in sheet.hardware}
    for sku in ("GN-970-ALM-30-30-30-B", "DIN-96-A4-5x16"):
        assert hardware[sku].quantity == 2
        assert set(hardware[sku].feature_ids) == pilot_ids

    # An upright has its own side of the same bracket, not the shelf's pilot.
    first_angle = trial_angles[0]
    upright = next(part for part in model.parts if part.part_id == first_angle.upright_id)
    upright_sheet = inspect_part(model, upright)
    screws = next(entry for entry in upright_sheet.hardware if entry.sku == first_angle.screw)
    assert first_angle.upright_hole in screws.feature_ids
    assert first_angle.horizontal_hole not in screws.feature_ids
    assert not sheet.physical_cutting_authorized


def test_walnut_hinge_inspection_matches_both_sides_of_the_assembly_connections():
    import csv
    import io

    from custombuild_worker.furniture_assembly import assembly_documents

    path = Path("examples/furniture/bookcase-walnut-base-700.json")
    model = build_furniture(FurnitureWorkspace.model_validate_json(path.read_bytes()).design)
    original_joints = model.joints
    trace = list(
        csv.DictReader(
            io.StringIO(assembly_documents(model)["assembly/connections.csv"].decode("utf-8-sig"))
        )
    )
    connections = [row for row in trace if row["joint_id"] in {"J95-3-1", "J95-3-2"}]
    assert len(connections) == 2

    for side, part_key, peer, fitting, fitting_features, screw_qty in (
        ("1", "cabinet-front-2", "base-side-2", "hardware", 2, 4),
        ("2", "base-side-2", "cabinet-front-2", "plate", 8, 8),
    ):
        part = next(p for p in model.parts if p.semantic_key == part_key)
        sheet = inspect_part(model, part)
        mates = {m.joint.joint_id: m for m in sheet.mates if m.semantic_key == peer}
        assert set(mates) == {"J95-3-1", "J95-3-2"}
        own_bores = set()
        for row in connections:
            mate = mates[row["joint_id"]]
            assert mate.joint.joint_type == "hinge"
            assert mate.part_id == next(p.part_id for p in model.parts if p.semantic_key == peer)
            for i, member in enumerate(mate.joint.members, 1):
                assert set(member.feature_ids) == set(row[f"feature_ids_{i}"].split())
                assert member.mating_face == row[f"mating_face_{i}"]
            own_bores.update(row[f"feature_ids_{side}"].split())
        hardware = {entry.sku: entry for entry in sheet.hardware}
        article = hardware[connections[0][fitting]]
        screws = hardware[connections[0]["screw"]]
        assert article.quantity == 2 and len(set(article.feature_ids)) == fitting_features
        assert screws.quantity == len(set(screws.feature_ids)) == screw_qty
        assert set(article.feature_ids) | set(screws.feature_ids) == own_bores
        assert own_bores <= {hole.feature_id for view in sheet.drawings for hole in view.holes}
        assert not sheet.physical_cutting_authorized

    assert model.joints == original_joints
