import csv
import hashlib
import io
import json
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest
from app.main import app
from custombuild_cad.bookcase_motion import verify_assembly_space
from custombuild_domain.enums import AssemblyDirection
from custombuild_domain.furniture import FurnitureWorkspace
from custombuild_domain.furniture_engine import build_furniture
from custombuild_worker import tasks
from custombuild_worker.bookcase_readback import verify_panel_documents, verify_panels_from_order
from custombuild_worker.cabinet_delivery import verify_cabinet_delivery
from custombuild_worker.furniture_review import build_furniture_review
from fastapi.testclient import TestClient
from pypdf import PdfReader

from tests.furniture_review_storage import install_review_storage

HEADERS = {"Authorization": "Bearer demo-nordic-owner"}
TENANT = "11111111-1111-4111-8111-111111111111"


def test_previous_cabinet_without_angles_keeps_its_original_joints():
    workspace = json.loads(Path("examples/furniture/bookcase-walnut-base-700.json").read_bytes())
    workspace["design"]["intent"].pop("trial_angle")
    with TestClient(app) as client:
        saved = client.post(
            "/v1/furniture/projects",
            headers=HEADERS,
            json={"name": str(uuid4()), "workspace": workspace},
        )
        assert saved.status_code == 201, saved.text
        body = saved.json()
        path = f"/v1/furniture/projects/{body['project']['id']}"
        eligibility = client.get(path + "/workshop-eligibility", headers=HEADERS).json()
        assert not eligibility["available"] and "91 bärande stomfogar" in eligibility["detail"]
        order = client.post(
            path + "/exports",
            headers=HEADERS,
            json={
                "expected_revision": body["draft"]["revision"],
                "expected_design_hash": eligibility["design_hash"],
                "purpose": "workshop_drawings",
            },
        )
        assert order.status_code == 409 and order.json()["detail"] == eligibility["detail"]


@pytest.mark.parametrize(
    ("width", "ratios", "bay", "opening", "back", "part_count"),
    [
        (700, [1_000_000], 1, 664, "back", 5),
        (1454, [450_000, 550_000], 2, 770, "back-b1", 6),
    ],
)
def test_bench_sample_from_an_outer_bay(width, ratios, bay, opening, back, part_count):
    workspace = json.loads(Path("examples/furniture/bookcase-walnut-base-700.json").read_bytes())
    workspace["design"]["intent"].update(
        width_um=width * 1000,
        divider_count=len(ratios) - 1,
        shelf_count=2,
        bay_width_ratios_ppm=ratios,
    )
    workspace["design"]["installation"]["width_um"] = (width + 60) * 1000
    payload = build_furniture_review(FurnitureWorkspace.model_validate(workspace))
    with (
        zipfile.ZipFile(io.BytesIO(payload)) as order,
        zipfile.ZipFile(io.BytesIO(order.read("inspection/fackprov.zip"))) as kit,
    ):
        manifest = json.loads(kit.read("manifest.json"))
        assert manifest["bay"] == bay and manifest["clear_width_um"] == opening * 1000
        assert len(manifest["part_ids"]) == part_count
        rows = csv.DictReader(io.StringIO(kit.read("placering.csv").decode("utf-8-sig")))
        targets = {r["part_name"]: r["part_id"] for r in rows}
        fits = json.loads(kit.read("sparpassning.json"))["joints"]
        assert {f["inserted_part_id"] for f in fits} == {
            targets[back],
            targets[f"shelf-r0-b{bay - 1}"],
        }
        assert len([p for p in kit.namelist() if p.endswith(".dxf")]) == 2 * part_count


def test_saved_cabinet_revision_download_and_direct_production_gate(monkeypatch, tmp_path):
    storage = install_review_storage(monkeypatch)
    workspace = json.loads(Path("examples/furniture/bookcase-walnut-base-700.json").read_bytes())
    with TestClient(app) as client:
        project = client.post("/v1/projects", headers=HEADERS, json={"name": str(uuid4())}).json()
        route = f"/v1/furniture/projects/{project['id']}"
        saved = client.put(
            route + "/draft",
            headers=HEADERS,
            json={
                "expected_revision": 0,
                "workspace": workspace,
            },
        )
        assert saved.status_code == 200, saved.text
        draft = saved.json()
        body = {
            "expected_revision": 1,
            "expected_design_hash": draft["preview"]["design"]["design_hash"],
        }
        blocked = client.post(
            route + "/exports", headers=HEADERS, json={**body, "purpose": "workshop_drawings"}
        )
        assert blocked.status_code == 409 and "uppmätt" in blocked.json()["detail"]
        queued = client.post(route + "/exports", headers=HEADERS, json=body)
        assert queued.status_code == 202, queued.text
        job = queued.json()["job_id"]
        assert tasks.generate_furniture_review.run(job, TENANT)["state"] == "succeeded"
        downloaded = client.get(route + f"/exports/{job}/download", headers=HEADERS)
        assert downloaded.status_code == 200
        assert len(storage.put_calls) == 1
        (tmp_path / "Custombuild-Valnot-Sex-Gangjarnsluckor.zip").write_bytes(downloaded.content)
        with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
            files = {p: archive.read(p) for p in archive.namelist()}
        with zipfile.ZipFile(io.BytesIO(files["inspection/fackprov.zip"])) as kit:
            manifest = json.loads(kit.read("manifest.json"))
            assert manifest["design_hash"] == draft["preview"]["design"]["design_hash"]
            assert (manifest["revision"], manifest["bay"], manifest["clear_width_um"]) == (
                1,
                2,
                692334,
            )
            ids = set(manifest["part_ids"])
            assert len(ids) == 7 and not manifest["production_qualified"]
            assert set(kit.namelist()) == {"manifest.json", *manifest["files"]}
            assert all(
                hashlib.sha256(kit.read(path)).hexdigest() == sha
                for path, sha in manifest["files"].items()
            )
            assert {p["part_id"] for p in json.loads(kit.read("bearbetning.json"))["parts"]} == ids
            assert all(
                kit.read(f"parts/{pid}/{side}.dxf") == files[f"parts/{pid}/{side}.dxf"]
                for pid in ids
                for side in ("A", "B")
            )

            def kit_rows(name):
                return list(csv.DictReader(io.StringIO(kit.read(name).decode("utf-8-sig"))))

            cuts = kit_rows("kaplista.csv")
            assert {p["part_id"] for p in cuts} == ids
            assert sorted(
                r["finished_width_mm"] for r in cuts if r["finished_height_mm"] == "660"
            ) == ["688.334"]
            assert len(kit_rows("vinkelprov.csv")) == 4
            assert len(kit_rows("luckprov.csv")) == 1
            corners = list(
                csv.DictReader(io.StringIO(files["inspection/sparkanter.csv"].decode("utf-8-sig")))
            )
            assert len(corners) == 120
            assert len({(r["spår_id"], r["hörn"]) for r in corners}) == 120
            assert {r["minsta_kant_mm"] for r in corners} == {"3.95", "4.2"}
            assert all(not row["resultat"] and not row["uppmätt_mm"] for row in corners)
            plan = list(
                csv.DictReader(
                    io.StringIO(files["inspection/kontrollplan.csv"].decode("utf-8-sig"))
                )
            )
            assert len([r for r in plan if "full längd" in r["villkor"]]) == 2
            assert all(
                r["design_hash"] == manifest["design_hash"] and not r["resultat"] for r in plan
            )
            survey = kit_rows("provmatning.csv")
            assert len(survey) == 21 and not any(r["uppmatt"] or r["resultat"] for r in survey)
            lands = [r for r in survey if "hörnavlastning" in r["kontroll"]]
            assert len(lands) == 4 and {r["nedre_grans"] for r in lands} == {"3.95"}
            operations = list(
                csv.DictReader(
                    io.StringIO(files["manufacturing/bearbetningar.csv"].decode("utf-8-sig"))
                )
            )
            assert kit_rows("bearbetningar.csv") == [r for r in operations if r["part_id"] in ids]
            assert len(operations) == len({row["feature_id"] for row in operations}) == 387
            assert sum(int(row["relief_count"]) for row in operations) == 200
            assert len({r["part_id"] for r in operations if r["both_sides"] == "JA"}) == 11
            assert (
                sum(any(float(r[k]) > 0 for k in r if k.startswith("utstick_")) for r in operations)
                == 105
            )
            assert sum(r["nedre_grans"] == "18" and r["ovre_grans"] == "18.1" for r in survey) == 2
            assert len(json.loads(kit.read("sparpassning.json"))["joints"]) == 4
            assert len(PdfReader(io.BytesIO(kit.read("Provprotokoll.pdf"))).pages) == 1
        preview = draft["preview"]
        rule = next(r for r in preview["rules"]["evaluations"] if r["rule_id"] == "CB-HARDWARE-001")
        assert rule["status"] == "WARNING"
        assert rule["values"]["unit"] == "fysiskt oprövade beslagssystem"
        assert all(sku in rule["detail"] for sku in ("J95-C24/0T-NI", "J95-P6T-NI", "SPAX"))
        assert "Provning av öppningsrörelse" in rule["detail"]
        handoff = json.loads(files["manufacturing/workshop-handoff.json"])
        assert handoff == preview["workshop_handoff"]
        assert [(o["bay"], o["zone"], o["state"]) for o in handoff["rear_openings"]] == [
            (bay, zone, state)
            for zone, state in (("upper", "covered"), ("base", "open"))
            for bay in range(1, 7)
        ]
        assert set(handoff["hardware_requirements"]) == {
            "hinge_and_plate_fit_in_actual_stock",
            "door_opening_clearance_with_neighbour_and_wall",
            "screw_withdrawal_in_actual_walnut",
            "loaded_door_cycles_and_moisture_movement",
        }
        report = json.loads(files["validation/review.json"])
        assert report["rules"] == preview["rules"]
        assert report["dependencies"]["hardware"] == preview["dependencies"]["hardware"]
        protocol = files["inspection/provprotokoll.txt"].decode()
        assert rule["detail"] in protocol and "inspection/gangjarnsprov.txt" in protocol
        proof = json.loads(files["inspection/door-hardware.json"])
        assert proof["hinge_connections"] == 12
        assert (proof["doors"], proof["hinges"], proof["plates"], proof["screws"]) == (
            6,
            12,
            12,
            72,
        )
        assert (proof["door_and_plate_bores"], proof["step_wood_parts"], proof["dxf_faces"]) == (
            90,
            62,
            124,
        )
        assert proof["design_hash"] == body["expected_design_hash"]
        assert json.loads(files["manifest.json"])["production_qualified"] is False
        result = build_furniture(FurnitureWorkspace.model_validate(draft["workspace"]).design)
        assert proof["carcass_joints_without_retention"] == []
        assert (proof["trial_retention_angles"], proof["trial_retention_pilots"]) == (91, 182)
        pages = [
            p.extract_text() for p in PdfReader(io.BytesIO(files["documents/assembly.pdf"])).pages
        ]
        brackets = [
            i for i, p in enumerate(pages) if "Fäst låsvinklarna efter stommonteringen" in p
        ]
        doors = [i for i, p in enumerate(pages) if "Haka på luckan i öppet läge" in p]
        assert len(doors) == 6 and len(brackets) == 12 and max(brackets) < min(doors)
        sheet = "inspection/luckprov-per-fack.csv"
        rows = list(csv.DictReader(io.StringIO(files[sheet].decode("utf-8-sig"))))
        assert [r["leaf"] for r in rows] == [f"cabinet-front-{i}" for i in range(6)]
        assert all(r["tested_mass_g"] == "" and r["cycles_completed"] == "" for r in rows)
        assert {r["width_um"] for r in rows} == {"688333", "688334"}
        assert "Prova varje angivet fack" in files["inspection/gangjarnsprov.txt"].decode()
        missing = b"\r\n".join(files[sheet].splitlines()[:-1]) + b"\r\n"
        with pytest.raises(ValueError, match="varje beställt fack"):
            verify_cabinet_delivery(result, {**files, sheet: missing})
        space = json.loads(files["assembly/required-space.json"])
        assert (space["world_min_um"], space["world_max_um"]) == (
            [-6000, -248000, 0],
            [4286000, 260000, 2518000],
        )
        carcass = result.shelving_result
        steps = carcass.assembly_graph.steps
        assert [s["step_number"] for s in space["steps"]] == [s.step_number for s in steps[:-6]]
        assert all(s.joint_ids == () for s in steps[-6:])
        # Lowering a shelf from above after the top is fitted crosses the upper panel.
        shelf = next(p for p in result.parts if p.semantic_key == "shelf-r0-b0")
        modified = tuple(
            step.model_copy(
                update={
                    "direction": AssemblyDirection.NEG_Z,
                    "motion_path": (AssemblyDirection.NEG_Z,),
                }
            )
            if shelf.part_id in step.moving_part_ids
            else step
            for step in steps
        )
        wrong_plan = carcass.model_copy(
            update={"assembly_graph": carcass.assembly_graph.model_copy(update={"steps": modified})}
        )
        with pytest.raises(ValueError, match="fri införingsväg"):
            verify_assembly_space(wrong_plan, files["design/model.step"])
        # Detect a consistent model/drawing error that would pass comparison with the model alone.
        altered = shelf.model_copy(
            update={
                "placement": shelf.placement.model_copy(
                    update={"z_um": shelf.placement.z_um + 1000}
                )
            }
        )
        with pytest.raises(ValueError, match="placering avviker"):
            verify_panels_from_order(
                result.model_copy(
                    update={"parts": tuple(altered if p == shelf else p for p in result.parts)}
                )
            )
        intent_path = "manufacturing/manufacturing-intent.json"
        intent = json.loads(files[intent_path])
        intent["parts"][0]["axis_mapping"]["thickness_axis"] = "wrong"
        with pytest.raises(ValueError, match="ämnesmått"):
            verify_panel_documents(result, {**files, intent_path: json.dumps(intent).encode()})
        connections = files["assembly/connections.csv"]
        hinges = {
            r["joint_id"]: r
            for r in csv.DictReader(io.StringIO(connections.decode("utf-8-sig")))
            if r["hardware"] == "J95-C24/0T-NI"
        }
        assert len(hinges) == 12
        overview = "\n".join(
            p.extract_text()
            for p in PdfReader(io.BytesIO(files["documents/assembly-overview.pdf"])).pages
        )
        for i in range(6):
            door = f"cabinet-front-{i}"
            support = "left-side" if i == 0 else f"base-side-{i}"
            assert f"{door} / {support}\nJ95-C24/0T-NI\n2\n" in overview
            for position in (1, 2):
                row = hinges[f"J95-{i + 1}-{position}"]
                assert (row["part_1"], row["part_2"]) == (door, support)
                assert (row["quantity"], row["plate_quantity"], row["screw_quantity"]) == (
                    "1",
                    "1",
                    "6",
                )
        front = next(p for p in result.parts if p.semantic_key == "cabinet-front-0")
        path = f"parts/{front.part_id}/B.dxf"
        good = files[path]
        # Swapping layers must fail even with correct circles and descriptive metadata.
        files[path] = good.replace(b"\n8\nDRILL_Z15MM\n", b"\n8\nDRILL_Z12.5MM\n", 1)
        with pytest.raises(ValueError, match="DXF-geometrin"):
            verify_cabinet_delivery(result, files)
        files[path] = good
        sheet = "manufacturing/bearbetningar.csv"
        original_sheet = files[sheet]
        files[sheet] = original_sheet.replace(b"DRILL_Z15MM", b"DRILL_Z12.5MM", 1)
        with pytest.raises(ValueError, match="Bearbetningslistan"):
            verify_panel_documents(result, files)
        files[sheet] = original_sheet
        # Mutate an actual CIRCLE coordinate without changing its descriptive metadata.
        lines = good.decode().splitlines()
        for index in range(0, len(lines) - 6, 2):
            if lines[index].strip() == "0" and lines[index + 1] == "CIRCLE":
                while lines[index].strip() != "10":
                    index += 2
                lines[index + 1] = str(float(lines[index + 1]) + 1)
                break
        files[path] = ("\n".join(lines) + "\n").encode()
        with pytest.raises(ValueError, match="DXF-geometrin"):
            verify_cabinet_delivery(result, files)
        files[path] = good.replace(b'"revision":1', b'"revision":2')
        with pytest.raises(ValueError, match="fel order eller revision"):
            verify_cabinet_delivery(result, files)
        files[path] = good
        files["bom/hardware.csv"] = files["bom/hardware.csv"].replace(
            b"J95-P6T-NI,12", b"J95-P6T-NI,11"
        )
        with pytest.raises(ValueError, match="Fel artikel eller antal"):
            verify_cabinet_delivery(result, files)


@pytest.mark.parametrize(
    "damage",
    [
        "missing",
        "duplicate",
        "wrong_support",
        "wrong_bores",
        "wrong_screws",
        "wrong_material_batch",
    ],
)
def test_hinge_map_damage_is_rejected_before_storage(monkeypatch, damage):
    from custombuild_worker import furniture_review

    storage = install_review_storage(monkeypatch)
    workspace = json.loads(Path("examples/furniture/bookcase-walnut-base-700.json").read_bytes())
    workspace["design"].pop("installation")
    workspace["design"]["intent"].update(
        width_um=1_054_001,
        height_um=1_200_000,
        divider_count=1,
        bay_width_ratios_ppm=[200_000, 800_000],
        shelf_count=1,
    )
    original = furniture_review.assembly_documents

    def damaged_register(result):
        files = original(result)
        if damage == "wrong_material_batch":
            name = "assembly/parts.csv"
            rows = list(csv.DictReader(io.StringIO(files[name].decode("utf-8-sig"))))
            rows[0]["material_batch_id"] = "unrelated-lot"
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
            files[name] = buffer.getvalue().encode("utf-8-sig")
            return files
        name = "assembly/connections.csv"
        lines = files[name].splitlines(keepends=True)
        index = next(i for i, line in enumerate(lines) if line.startswith(b"J95-2-1,"))
        row = lines[index]
        lines[index] = {
            "missing": b"",
            "duplicate": row + row,
            "wrong_support": row.replace(b",base-side-1,right,", b",left-side,right,"),
            "wrong_bores": row.replace(b"J95-2-1-cup-screw-1", b"J95-2-2-cup-screw-1"),
            "wrong_screws": row.replace(b",6\n", b",5\n"),
        }[damage]
        assert lines[index] != row
        files[name] = b"".join(lines)
        return files

    monkeypatch.setattr(furniture_review, "assembly_documents", damaged_register)
    with TestClient(app) as client:
        project = client.post("/v1/projects", headers=HEADERS, json={"name": str(uuid4())}).json()
        route = f"/v1/furniture/projects/{project['id']}"
        draft = client.put(
            route + "/draft", headers=HEADERS, json={"expected_revision": 0, "workspace": workspace}
        )
        assert draft.status_code == 200, draft.text
        queued = client.post(
            route + "/exports",
            headers=HEADERS,
            json={
                "expected_revision": 1,
                "expected_design_hash": draft.json()["preview"]["design"]["design_hash"],
            },
        )
        assert queued.status_code == 202, queued.text
        job = queued.json()["job_id"]
        with pytest.raises(ValueError, match="förbindels|Dubblerade|batch"):
            tasks.generate_furniture_review.run(job, TENANT)
        assert not storage.put_calls
        assert client.get(route + f"/exports/{job}", headers=HEADERS).json()["state"] == "failed"
        assert client.get(route + f"/exports/{job}/download", headers=HEADERS).status_code == 404


def test_worker_rejects_missing_plate_pilot_before_object_storage(monkeypatch):
    from custombuild_worker import furniture_review

    storage = install_review_storage(monkeypatch)
    workspace = json.loads(Path("examples/furniture/bookcase-walnut-base-700.json").read_bytes())
    workspace["design"].pop("installation")
    workspace["design"]["intent"].update(
        width_um=800_000, height_um=1200_000, divider_count=0, shelf_count=1
    )
    export_dxf = furniture_review.dxf_for_part

    def broken(part, side, **kwargs):
        raw = export_dxf(part, side, **kwargs)
        if any(f.feature_id == "J95-1-1-plate-1-1" and f.side == side for f in part.features):
            # Replace the real bore entity type; leave its operation metadata untouched.
            return raw.replace(b"\nCIRCLE\n", b"\nPOINT\n", 1)
        return raw

    monkeypatch.setattr(furniture_review, "dxf_for_part", broken)
    with TestClient(app) as client:
        project = client.post("/v1/projects", headers=HEADERS, json={"name": str(uuid4())}).json()
        route = f"/v1/furniture/projects/{project['id']}"
        saved = client.put(
            route + "/draft",
            headers=HEADERS,
            json={
                "expected_revision": 0,
                "workspace": workspace,
            },
        )
        assert saved.status_code == 200, saved.text
        queued = client.post(
            route + "/exports",
            headers=HEADERS,
            json={
                "expected_revision": 1,
                "expected_design_hash": saved.json()["preview"]["design"]["design_hash"],
            },
        )
        assert queued.status_code == 202
        job_id = queued.json()["job_id"]
        with pytest.raises(ValueError, match="Oväntad DXF-geometri"):
            tasks.generate_furniture_review.run(job_id, TENANT)
        assert client.get(route + f"/exports/{job_id}", headers=HEADERS).json()["state"] == "failed"
        assert not storage.put_calls
        assert client.get(route + f"/exports/{job_id}/download", headers=HEADERS).status_code == 404
