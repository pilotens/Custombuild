"""Cross-check the actual workshop handoff against the independent panel geometry."""

import csv
import io
import json

from custombuild_cad.bookcase_readback import PLANES, panel_cut, physical_face, size
from custombuild_domain.furniture_engine import FurnitureResult

from .bookcase_drawings import mm

MACHINING_PATH = "manufacturing/bearbetningar.csv"
MACHINING_NOTE = (
    "Läs bearbetningar.csv före CAM. U/V i mm från färdigkonturens nedre vänstra hörn "
    "på båda sidor, utan spegling. Kontrollera A/B, fysisk sida, skala och vändning mot "
    "ett asymmetriskt mått. Använd färdigkonturen OUTLINE en gång per del. "
    "DRILL är hål, GROOVE är spår och RELIEF hör till spåret. Fräs hörnavlastningen "
    "tillsammans med spåret. Z anger djup från angiven yta i mm. THRU är genomgående. "
    "Utstick anger hur långt modellens verktygsområde går utanför färdigkonturen. "
    "Kontrollera verkligt verktyg, hållare, fixtur och grannämnen vid båda uppspänningarna. "
    "Stoppa vid avvikelse eller om lagernamn försvinner vid import.\n"
)


def machining_sheet(result: FurnitureResult, intent: bytes) -> bytes:
    """One row per cut, with the relief kept in the same row as its parent groove."""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        (
            "revision",
            "design_hash",
            "part_id",
            "part_name",
            "feature_id",
            "side",
            "physical_face",
            "both_sides",
            "dxf_layer",
            "U_mm",
            "V_mm",
            "diameter_mm",
            "width_mm",
            "length_mm",
            "depth_mm",
            "tolerance_mm",
            "relief_layer",
            "relief_count",
            "relief_radius_mm",
            "utstick_U_min_mm",
            "utstick_U_max_mm",
            "utstick_V_min_mm",
            "utstick_V_max_mm",
        )
    )
    entries = json.loads(intent)["parts"]
    for part in sorted(result.parts, key=lambda p: p.semantic_key):
        cuts = [
            op
            for record in entries
            if record["part_id"] == part.part_id
            for op in record["features"]
            if op["kind"] != "OUTER_CONTOUR"
        ]
        operations = {op["feature_id"]: op for op in cuts}
        if len(operations) != len(cuts) or operations.keys() != {
            f.feature_id for f in part.features
        }:
            raise ValueError(
                f"Fel antal bearbetningar i tillverkningsunderlaget för {part.part_id}."
            )
        faces = {physical_face(part, f) for f in part.features}
        for f in sorted(part.features, key=lambda feature: feature.feature_id):
            cut = panel_cut(part, f)
            face = physical_face(part, f)
            a, b, _, _ = PLANES[face]
            stock = size(part)
            side = "A" if face == part.a_side.value else "B"
            op = operations[f.feature_id]
            # A slot open at both ends has no corner circles on its long edges.
            # Use only the actual circles and the explicitly declared tool exits.
            radius = cut.radius
            exits = f.open_end_reliefs
            u2, v2 = cut.u + cut.width, cut.v + cut.length
            x = cut.u - radius if not cut.width or "u_min" in exits else cut.u
            y = cut.v - radius if not cut.width or "v_min" in exits else cut.v
            right = u2 + radius if not cut.width or "u_max" in exits else u2
            top = v2 + radius if not cut.width or "v_max" in exits else v2
            for u, v in cut.corners:
                x, y = min(x, u - radius), min(y, v - radius)
                right, top = max(right, u + radius), max(top, v + radius)
            expected = {
                "kind": f.kind.value.upper(),
                "side": side,
                "through": f.through,
                "x_um": cut.u,
                "y_um": cut.v,
                "depth_um": cut.depth,
                "width_um": cut.width or None,
                "length_um": cut.length or None,
                "diameter_um": None if cut.width else radius * 2,
                "corner_relief_radius_um": radius if cut.width else None,
                "tolerance_um": f.tolerance_um,
                "cutter_envelope_um": {
                    "x_um": x,
                    "y_um": y,
                    "width_um": right - x,
                    "height_um": top - y,
                },
            }
            if any(op[k] != value for k, value in expected.items()) or set(
                op["open_end_reliefs"]
            ) != set(f.open_end_reliefs):
                raise ValueError(f"Bearbetning eller verktygsutrymme avviker för {f.feature_id}.")
            suffix = "THRU" if f.through else f"Z{mm(cut.depth)}MM"
            writer.writerow(
                (
                    result.spec.revision,
                    result.design_hash,
                    part.part_id,
                    part.semantic_key,
                    f.feature_id,
                    side,
                    face,
                    "JA" if len(faces) > 1 else "NEJ",
                    f"{op['kind']}_{suffix}",
                    mm(cut.u),
                    mm(cut.v),
                    "" if cut.width else mm(2 * radius),
                    mm(cut.width) if cut.width else "",
                    mm(cut.length) if cut.length else "",
                    mm(cut.depth),
                    mm(f.tolerance_um),
                    f"RELIEF_{suffix}" if cut.corners else "",
                    len(cut.corners),
                    mm(radius) if cut.corners else "",
                    mm(max(0, -x)),
                    mm(max(0, right - stock[a])),
                    mm(max(0, -y)),
                    mm(max(0, top - stock[b])),
                )
            )
    return out.getvalue().encode("utf-8-sig")
