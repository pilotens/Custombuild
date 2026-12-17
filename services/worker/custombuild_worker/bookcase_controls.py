"""Order-specific inspection records. Blank evidence is never a release decision."""

import csv
import io
import json

from custombuild_domain.furniture_engine import FurnitureResult
from custombuild_manufacturing.model import um_to_mm


def inspection_records(result: FurnitureResult, fits_payload: bytes) -> dict[str, bytes]:
    design = result.shelving_result
    assert design is not None
    parts = {p.part_id: p for p in result.parts}
    identity = (result.spec.revision, result.design_hash)
    fits = json.loads(fits_payload)
    if (fits["revision"], fits["design_hash"]) != identity:
        raise ValueError("Spårprovet tillhör en annan revision.")
    rows = fits["joints"]
    sides = io.StringIO(newline="")
    corners = csv.writer(sides, lineterminator="\n")
    corners.writerow(
        (
            "revision",
            "design_hash",
            "värddel",
            "part_id",
            "hylla",
            "spår_id",
            "hörn",
            "minsta_kant_mm",
            "uppmätt_mm",
            "mätosäkerhet_mm",
            "flisfri",
            "protokoll",
            "resultat",
        )
    )
    for row in rows:
        land = row["minimum_rear_land_um"]
        if land is not None:
            host, shelf = parts[row["host_id"]], parts[row["inserted_part_id"]]
            for corner in ("nedre", "övre"):
                corners.writerow(
                    (
                        *identity,
                        host.semantic_key,
                        host.part_id,
                        shelf.semantic_key,
                        row["groove_id"],
                        corner,
                        um_to_mm(land),
                        "",
                        "",
                        "",
                        "",
                        "",
                    )
                )

    plan = io.StringIO(newline="")
    writer = csv.writer(plan, lineterminator="\n")
    writer.writerow(
        (
            "revision",
            "design_hash",
            "skede",
            "kontroll",
            "villkor",
            "ansvarig",
            "datum",
            "bevis",
            "avvikelse",
            "resultat",
        )
    )

    def check(stage: str, item: str, condition: str) -> None:
        writer.writerow((*identity, stage, item, condition, "", "", "", "", ""))

    check("Offert", "Ansvar", "Avtala konstruktion, CAM, material, prov, omarbete och leverans.")
    check(
        "Offert", "Version", "Matcha manifest, del-ID och ritningar. Bekräfta etappen skriftligt."
    )
    check(
        "Inköp", "Material", "Verifiera träslag, skivuppbyggnad, fiber, batch och klimatintervall."
    )
    check("Inköp", "Ytprov", "Godkänn kulör och yta. Mät provets passytor efter slutbehandling.")
    check("Inköp", "Råformat", "Bekräfta obrutna ämnen med kapmån per kant enligt kaplistan.")
    check("Beredning", "CAM", "Stäm av lager, antal och djup mot bearbetningar.csv vid import.")
    check("Beredning", "Vändning", "Kontrollera U/V, A/B och asymmetrisk referens efter vändning.")
    check("Beredning", "Frigång", "Verifiera verktyg, hållare, utstick, fixtur och grannämnen.")
    check("Prov", "Mätning", "Dokumentera metod och osäkerhet. Hela mätintervallet ska rymmas.")
    if design.spec.parameters.shelf_count:
        check(
            "Prov", "Spårkanter", "Mät båda hörnen per hyllspår enligt sparkanter.csv. Inga flisor."
        )
    check("Prov", "Rygg", "Torrmontera och kontrollera instick i båda ändlägen vid bruksfukt.")
    if design.spec.parameters.door_hinge:
        check("Prov", "Luckor", "Prova varje fack med beslag, verklig yta, vägg och grannlucka.")
    for part in result.parts:
        if part.semantic_key not in {"top", "bottom"}:
            continue
        count = sum(r["host_id"] == part.part_id for r in rows)
        check(
            "Prov",
            f"{part.semantic_key} · {part.part_id}",
            f"Kontrollera {um_to_mm(part.finished_size.width_um)} mm i full längd efter lossning. "
            f"Mät alla {count} värdspår från gemensamt datum och verifiera samtidig passning.",
        )
    check(
        "Prov", "Lastfall", "Verifiera egenvikt, last på varje bärande nivå, fogar och förankring."
    )
    check("Prov", "Plats", "Verifiera list, tak, vägg, golv, lyftutrymme och inbärning på plats.")
    check("Serie", "Start", "Kräv godkänt första exemplar och separat beslut om seriestart.")
    check(
        "Serie",
        "Process",
        "Kontrollera första och sista del samt efter omspänning och byte "
        "av verktyg eller batch. Spärra allt sedan senaste godkända kontroll vid avvikelse.",
    )
    check(
        "Leverans",
        "Avprickning",
        f"Matcha {len(parts)} del-ID och etiketter mot kaplista. "
        "Kontrollera varje artikel och antal mot bom/hardware.csv.",
    )
    check(
        "Leverans",
        "Transport",
        "Skydda kanter och ytor mot tryck och väta. Stöd långdelarna. "
        "Dokumentera skick vid avsändning och mottagning. Kontrollera form efter konditionering.",
    )
    records = {"inspection/kontrollplan.csv": plan.getvalue().encode("utf-8-sig")}
    if design.spec.parameters.shelf_count:
        records["inspection/sparkanter.csv"] = sides.getvalue().encode("utf-8-sig")
    return records
