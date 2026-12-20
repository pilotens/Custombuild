from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from custombuild_domain.bookcase_motion import AssemblySpace
from custombuild_domain.bookcase_site import WALL_NAMES, StandingSiteReview
from custombuild_domain.cabinet_doors import HINGE, PLATE, SCREW, DoorMount, door_mounts
from custombuild_manufacturing import (
    canonical_json_bytes,
    dado_retention_evidence_missing,
)
from custombuild_manufacturing.model import um_to_mm
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

PAGE_WIDTH, PAGE_HEIGHT = float(A4[0]), float(A4[1])
MARGIN = 42
INK = HexColor("#17211c")
MUTED = HexColor("#68746d")
ACCENT = HexColor("#26754f")
WARNING = HexColor("#b36a1d")
BLOCK = HexColor("#b13a3a")
TWO_PERSON_WEIGHT_G = 20_000
TWO_PERSON_LENGTH_UM = 1_800_000
ASSEMBLY_PARTS_PER_PAGE = 10
ASSEMBLY_TOOL_CATALOG: dict[str, tuple[str, bool]] = {
    "hex-key-4mm": ("4 mm insexnyckel", True),
    "mallet": ("Gummiklubba", True),
    # The graph currently names this aid but does not define dimensions,
    # clamping capacity or an approved work instruction.  Keep it visible and
    # unresolved instead of silently treating the identifier as a real jig.
    "panel-positioning-jig": ("Panelpositioneringsjigg", False),
}


@dataclass(frozen=True, slots=True)
class ExplodedBox:
    part_id: str
    semantic_key: str
    moving: bool
    bounds_um: tuple[int, int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class AssemblyGroupPlan:
    step_id: str
    moving_part_ids: tuple[str, ...]
    weight_g: int
    bounds_um: tuple[int, int, int, int, int, int]
    max_dimension_um: int
    minimum_people_floor: int
    requires_external_lift_plan: bool


@dataclass(frozen=True, slots=True)
class AssemblyManualPlan:
    groups: tuple[AssemblyGroupPlan, ...]
    tool_ids: tuple[str, ...]
    unresolved_tool_ids: tuple[str, ...]

    @property
    def requires_external_work_preparation(self) -> bool:
        return bool(self.unresolved_tool_ids) or any(
            group.requires_external_lift_plan for group in self.groups
        )


DOCUMENT_RENDERER_VERSION = "reportlab-production-documents-1.5.0"
ASSEMBLY_READINESS_SCHEMA_VERSION = "custombuild.assembly-readiness.v1"
RETENTION_TRUST_SCHEMA_VERSION = "custombuild.joint-retention-binding.v2"


@dataclass(frozen=True, slots=True)
class VerifiedRetentionTrust:
    """One immutable trust snapshot promoted only after canonical worker preflight.

    A structurally complete ``JointRetentionContract`` cannot establish issuer
    authenticity by itself.  The worker constructs this descriptor from the
    server-owned frozen snapshot only after the API trust gate has re-read the
    signed evidence, checked the activated registry and compared the complete
    snapshot.  Document renderers accept no mapping-shaped substitute.
    """

    schema_version: str
    application_class: str
    storage_evidence_id: str
    storage_evidence_sha256: str
    base_design_hash: str
    joint_geometry_sha256: str
    registry_sha256: str
    issuer_id: str
    key_id: str
    signed_evidence_id: str
    signed_evidence_expires_at: str
    system_id: str
    system_version: str
    contract_sha256: str

    @classmethod
    def from_verified_snapshot(cls, value: object) -> VerifiedRetentionTrust:
        """Parse the exact v2 snapshot after, never instead of, trust verification."""

        field_names = tuple(cls.__dataclass_fields__)
        if not isinstance(value, Mapping) or set(value) != set(field_names):
            raise ValueError("verified retention trust snapshot has an invalid field set")
        normalized: dict[str, str] = {}
        for field_name in field_names:
            field_value = value.get(field_name)
            if type(field_value) is not str or not field_value:
                raise ValueError(
                    f"verified retention trust snapshot {field_name} must be a non-empty string"
                )
            normalized[field_name] = field_value
        if normalized["schema_version"] != RETENTION_TRUST_SCHEMA_VERSION:
            raise ValueError("verified retention trust snapshot schema is unsupported")
        if normalized["application_class"] != "load_bearing_carcass_dado":
            raise ValueError("verified retention trust application class is unsupported")
        for field_name in (
            "storage_evidence_sha256",
            "base_design_hash",
            "joint_geometry_sha256",
            "registry_sha256",
            "contract_sha256",
        ):
            digest = normalized[field_name]
            if len(digest) != 64 or any(
                character not in "0123456789abcdef" for character in digest
            ):
                raise ValueError(
                    f"verified retention trust snapshot {field_name} is not canonical SHA-256"
                )
        try:
            evidence_uuid = UUID(normalized["storage_evidence_id"])
        except ValueError as exc:
            raise ValueError("verified retention storage evidence ID is not a UUID") from exc
        if str(evidence_uuid) != normalized["storage_evidence_id"]:
            raise ValueError("verified retention storage evidence ID is not canonical")
        try:
            expiry = datetime.fromisoformat(normalized["signed_evidence_expires_at"])
        except ValueError as exc:
            raise ValueError("verified retention signed-evidence expiry is malformed") from exc
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            raise ValueError("verified retention signed-evidence expiry must include a timezone")
        return cls(**normalized)

    def matches_contract(self, contract: Any) -> bool:
        """Require every descriptor field that can be rebuilt from the frozen contract."""

        if contract is None:
            return False
        try:
            contract_sha256 = hashlib.sha256(canonical_json_bytes(contract)).hexdigest()
            application_class = str(
                getattr(contract.application_class, "value", contract.application_class)
            )
            return (
                self.application_class == application_class
                and self.storage_evidence_sha256 == contract.evidence_sha256
                and self.signed_evidence_id == contract.evidence_id
                and self.joint_geometry_sha256 == contract.joint_geometry_sha256
                and self.system_id == contract.system_id
                and self.system_version == contract.system_version
                and self.contract_sha256 == contract_sha256
            )
        except (AttributeError, TypeError, ValueError):
            return False


def _verified_retention_trust(
    design: Any,
    retention_trust: object | None,
) -> VerifiedRetentionTrust | None:
    """Return an explicitly promoted descriptor only when it binds this exact contract."""

    if not isinstance(retention_trust, VerifiedRetentionTrust):
        return None
    retention = getattr(getattr(design, "spec", None), "joint_retention", None)
    if (
        retention is None
        or dado_retention_evidence_missing(design)
        or not retention_trust.matches_contract(retention)
    ):
        return None
    return retention_trust


def _canvas() -> tuple[io.BytesIO, Canvas]:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4, invariant=1, pageCompression=1)
    canvas.setTitle("Custombuild production document")
    canvas.setAuthor("Custombuild deterministic document engine")
    return buffer, canvas


def _finish(buffer: io.BytesIO, canvas: Canvas) -> bytes:
    canvas.save()
    return buffer.getvalue()


def _header(canvas: Canvas, title: str, subtitle: str) -> float:
    canvas.setFillColor(INK)
    canvas.setFont("Helvetica-Bold", 18)
    canvas.drawString(MARGIN, PAGE_HEIGHT - MARGIN, title)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(MARGIN, PAGE_HEIGHT - MARGIN - 16, subtitle)
    canvas.setStrokeColor(ACCENT)
    canvas.setLineWidth(1.5)
    canvas.line(MARGIN, PAGE_HEIGHT - MARGIN - 26, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - MARGIN - 26)
    return PAGE_HEIGHT - MARGIN - 46


def _footer(canvas: Canvas, text: str) -> None:
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 22, text)


def _part_dimensions(part: Any) -> tuple[float, float, float]:
    size = part.finished_size
    return size.width_um / 1000, size.depth_um / 1000, size.height_um / 1000


def bom_pdf(
    design: Any,
    retention_trust: VerifiedRetentionTrust | None = None,
) -> bytes:
    buffer, canvas = _canvas()
    y = _header(canvas, "Material- och komponentlista", f"Designhash {design.design_hash}")
    canvas.setFont("Helvetica-Bold", 8)
    for x, title in (
        (MARGIN, "Del-ID"),
        (238, "Roll"),
        (338, "Mått mm"),
        (446, "Konservativ bruttovikt"),
    ):
        canvas.drawString(x, y, title)
    y -= 14
    canvas.setFont("Helvetica", 7.5)
    for part in sorted(design.parts, key=lambda item: item.semantic_key):
        if y < 55:
            _footer(canvas, "Screeningunderlag – ej produktcertifiering")
            canvas.showPage()
            y = _header(canvas, "Material- och komponentlista", "Fortsättning")
        width, depth, height = _part_dimensions(part)
        canvas.setFillColor(INK)
        canvas.drawString(MARGIN, y, part.part_id[:24])
        canvas.drawString(238, y, part.role.value)
        canvas.drawRightString(448, y, f"{width:g} × {depth:g} × {height:g}")
        canvas.drawRightString(PAGE_WIDTH - MARGIN, y, f"{part.weight_g / 1000:.2f} kg")
        y -= 12
    y -= 6
    canvas.setStrokeColor(HexColor("#d6ddd8"))
    canvas.line(MARGIN, y, PAGE_WIDTH - MARGIN, y)
    y -= 15
    hardware = Counter(
        joint.hardware_sku
        for joint in design.joints
        for _ in range(joint.hardware_count)
        if joint.hardware_sku
    )
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(MARGIN, y, "Beslagsidentifierare och retentionskontrakt")
    canvas.setFont("Helvetica", 8)
    retention = getattr(getattr(design, "spec", None), "joint_retention", None)
    retention_resolved = retention is not None and not dado_retention_evidence_missing(design)
    verified_trust = _verified_retention_trust(design, retention_trust)
    for sku, quantity in sorted(hardware.items()):
        y -= 12
        if (
            retention is not None
            and retention_resolved
            and sku == retention.hardware_sku
            and verified_trust is not None
        ):
            status = "SERVERVERIFIERAD CERTIFIERARSIGNATUR"
        elif retention is not None and retention_resolved and sku == retention.hardware_sku:
            status = (
                f"{retention.system_id}@{retention.system_version} – STRUKTURELLT BUNDET, "
                "KÄLLAUTENTICITET EJ FASTSTÄLLD"
            )
        else:
            status = "EJ VERIFIERAD"
        canvas.drawString(MARGIN, y, sku)
        canvas.drawRightString(PAGE_WIDTH - MARGIN, y, str(quantity))
        y -= 10
        canvas.setFont("Helvetica", 6.5)
        y = _draw_wrapped_text(
            canvas,
            "Status: " + status,
            MARGIN,
            y,
            max_chars=120,
            leading=8,
        )
        if verified_trust is not None and retention is not None and sku == retention.hardware_sku:
            y -= 2
            y = _draw_wrapped_text(
                canvas,
                (
                    f"System {retention.system_id}@{retention.system_version}; certifierare "
                    f"{verified_trust.issuer_id} / nyckel {verified_trust.key_id}; "
                    f"signerat evidens {verified_trust.signed_evidence_id}; giltigt till "
                    f"{verified_trust.signed_evidence_expires_at}; lagrings-SHA-256 "
                    f"{verified_trust.storage_evidence_sha256}; register-SHA-256 "
                    f"{verified_trust.registry_sha256}; kontrakts-SHA-256 "
                    f"{verified_trust.contract_sha256}."
                ),
                MARGIN,
                y,
                max_chars=120,
                leading=8,
            )
            y -= 2
            y = _draw_wrapped_text(
                canvas,
                (
                    "Kontrollera aktuell revokering och giltighet mot den hämtade signerade "
                    "originalfilen och det aktiverade registret före fysisk användning. "
                    "Generationssnapshoten auktoriserar inte kapning eller montering."
                ),
                MARGIN,
                y,
                max_chars=120,
                leading=8,
            )
        canvas.setFont("Helvetica", 8)
    _footer(canvas, "Genererad deterministiskt från fryst DesignSpec")
    return _finish(buffer, canvas)


def hardware_csv(
    design: Any,
    retention_trust: VerifiedRetentionTrust | None = None,
) -> bytes:
    """Return exact retention provenance or fail-closed hardware identifiers."""

    quantities: Counter[str] = Counter()
    joint_ids: dict[str, list[str]] = {}
    affected_part_ids: dict[str, set[str]] = {}
    joints_by_sku: dict[str, list[Any]] = {}
    for joint in design.joints:
        if not joint.hardware_sku or joint.hardware_count <= 0:
            continue
        quantities[joint.hardware_sku] += joint.hardware_count
        joint_ids.setdefault(joint.hardware_sku, []).append(joint.joint_id)
        joints_by_sku.setdefault(joint.hardware_sku, []).append(joint)
        affected_part_ids.setdefault(joint.hardware_sku, set()).update(
            member.part_id for member in joint.members
        )
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        (
            "hardware_sku",
            "quantity",
            "source_joint_ids",
            "affected_part_ids",
            "catalog_system_id",
            "catalog_system_version",
            "catalog_entry_sha256",
            "catalog_authenticity_status",
            "storage_evidence_id",
            "storage_evidence_sha256",
            "trust_registry_sha256",
            "certifier_issuer_id",
            "certifier_key_id",
            "signed_evidence_expires_at",
            "retention_contract_sha256",
            "evidence_id",
            "evidence_sha256",
            "installation_instruction_id",
            "installation_instruction_version",
            "installation_instruction_sha256",
            "applicable_materials",
            "joint_geometry_sha256",
            "minimum_applicable_thickness_um",
            "maximum_applicable_thickness_um",
            "rated_shear_design_load_n",
            "verified_shear_capacity_n",
            "rated_withdrawal_design_load_n",
            "verified_withdrawal_capacity_n",
            "safety_factor_permille",
            "selection_status",
            "required_action",
        )
    )
    verified_trust = _verified_retention_trust(design, retention_trust)
    for sku, quantity in sorted(quantities.items()):
        joints = joints_by_sku[sku]
        contracts = tuple(getattr(joint, "retention", None) for joint in joints)
        contract = (
            contracts[0] if contracts and all(item == contracts[0] for item in contracts) else None
        )
        contract_is_bound = (
            contract is not None
            and all(
                str(getattr(joint.joint_type, "value", joint.joint_type)).casefold() == "dado"
                for joint in joints
            )
            and not dado_retention_evidence_missing(design)
        )
        trust_for_contract = (
            verified_trust
            if contract is not None
            and contract_is_bound
            and verified_trust is not None
            and verified_trust.matches_contract(contract)
            else None
        )
        if contract is not None and contract_is_bound:
            load_cases = {item.mode.value: item for item in contract.load_cases}
            trust_fields: tuple[Any, ...]
            if trust_for_contract is not None:
                authenticity_status = (
                    "CERTIFIER_SIGNED_ENTRY_SERVER_VERIFIED_FOR_GENERATION_SNAPSHOT"
                )
                trust_fields = (
                    trust_for_contract.storage_evidence_id,
                    trust_for_contract.storage_evidence_sha256,
                    trust_for_contract.registry_sha256,
                    trust_for_contract.issuer_id,
                    trust_for_contract.key_id,
                    trust_for_contract.signed_evidence_expires_at,
                    trust_for_contract.contract_sha256,
                )
                selection_status = "SERVER_VERIFIED_RETENTION_APPLICATION"
                required_action = (
                    "Archive and re-verify the exact downloaded signed evidence against the "
                    "activated registry, including current revocation and expiry, before physical "
                    "use. This verified generation snapshot does not authorize physical assembly "
                    "or cutting."
                )
            else:
                authenticity_status = "NOT_ESTABLISHED_BY_CURRENT_MVP"
                trust_fields = ("",) * 7
                selection_status = "STRUCTURALLY_COMPLETE_RETENTION_APPLICATION"
                required_action = (
                    "The structural application is checksum-bound, but no verified trust "
                    "descriptor was supplied to the document renderer. Treat source authenticity "
                    "as unverified; this design evidence does not authorize physical assembly or "
                    "cutting."
                )
            catalog_fields: tuple[Any, ...] = (
                contract.system_id,
                contract.system_version,
                contract.catalog_entry_sha256,
                authenticity_status,
                *trust_fields,
                contract.evidence_id,
                contract.evidence_sha256,
                contract.installation_instruction_id,
                contract.installation_instruction_version,
                contract.installation_instruction_sha256,
                "|".join(
                    f"{item.material_id}@{item.material_version}"
                    for item in contract.applicable_materials
                ),
                contract.joint_geometry_sha256,
                contract.minimum_applicable_thickness_um,
                contract.maximum_applicable_thickness_um,
                load_cases["shear"].rated_design_load_n,
                load_cases["shear"].verified_capacity_n,
                load_cases["withdrawal"].rated_design_load_n,
                load_cases["withdrawal"].verified_capacity_n,
                contract.safety_factor_permille,
            )
        else:
            catalog_fields = ("",) * 25
            selection_status = "UNVERIFIED_IDENTIFIER"
            required_action = (
                "Treat this value as an unverified identifier only. Select a versioned "
                "mechanical catalog item and verify capacity and boring pattern; "
                "adhesives are prohibited."
            )
        writer.writerow(
            (
                sku,
                quantity,
                "|".join(sorted(joint_ids[sku])),
                "|".join(sorted(affected_part_ids[sku])),
                *catalog_fields,
                selection_status,
                required_action,
            )
        )
    unresolved_front_ids = _unresolved_front_hardware_part_ids(design)
    if unresolved_front_ids:
        writer.writerow(
            (
                "",
                "",
                "",
                "|".join(unresolved_front_ids),
                *("",) * 25,
                "EXTERNAL_SELECTION_REQUIRED",
                (
                    "Select versioned hinges or other mechanical front hardware and verify "
                    "the exact boring pattern; fronts are not mountable until then."
                ),
            )
        )
    return output.getvalue().encode("utf-8")


def _unresolved_front_hardware_part_ids(design: Any) -> tuple[str, ...]:
    # No current cabinet-front contract binds hardware type, catalogue version,
    # boring pattern or mechanical verification. DADO retention contracts are
    # deliberately scoped to DADO joints and cannot make a front mountable.
    return tuple(
        sorted(
            part.part_id
            for part in design.parts
            if str(getattr(part.role, "value", part.role)) == "cabinet_front"
        )
    )


def assembly_manual_pdf(
    design: Any,
    retention_trust: VerifiedRetentionTrust | None = None,
    *,
    package_design_hash: str | None = None,
    assembly_space: AssemblySpace | None = None,
    standing_site: StandingSiteReview | None = None,
    workshop_profile: str | None = None,
) -> bytes:
    buffer, canvas = _canvas()
    identity = f"Designhash {design.design_hash}"
    if package_design_hash:
        identity = f"Designhash {package_design_hash} · rev {design.spec.revision}"
    steps = design.assembly_graph.steps
    part_by_id = {part.part_id: part for part in design.parts}
    manual_plan = _assembly_manual_plan(design)
    travel = {s.step_number: s.travel_um for s in assembly_space.steps} if assembly_space else {}
    y = _header(
        canvas,
        "Monteringsanvisning" if workshop_profile else "START HÄR – monteringsgranskning",
        identity,
    )
    canvas.setFillColor(BLOCK)
    canvas.setFont("Helvetica-Bold", 10)
    canvas.drawString(
        MARGIN,
        y,
        f"Monteringsprofil: {workshop_profile}"
        if workshop_profile
        else "EJ FRISLÄPPT SOM KUNDMANUAL ELLER FÖR FYSISK MONTERING",
    )
    y -= 20
    canvas.setFillColor(INK)
    canvas.setFont("Helvetica", 8)
    y = _draw_wrapped_text(
        canvas,
        "Läs documents/installation.pdf före steg 1. Den anger vägginfästning, "
        "uppställning, lyfthjälp, fuktområde och verktyg för denna plats."
        if workshop_profile
        else "Dokumentet är ett designgranskningsunderlag. Ansvarig montör ska fastställa "
        "lyftplan, arbetsberedning, fixturer, infästningar och lokala säkerhetsåtgärder "
        "innan arbetet påbörjas.",
        MARGIN,
        y,
        max_chars=105,
    )
    y -= 5
    canvas.setFillColor(BLOCK)
    canvas.setFont("Helvetica-Bold", 8)
    y = _draw_wrapped_text(
        canvas,
        "LIMFRI POLICY: lim, fogmassa, epoxy och annan adhesiv låsning är förbjuden. "
        "Ett vanligt DADO-spår visar endast geometri och lokalt upplag. Fysisk montering "
        "kräver verifierad självlåsning eller en demonterbar mekanisk säkring.",
        MARGIN,
        y,
        max_chars=105,
    )
    y -= 5
    canvas.setFillColor(INK)
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(MARGIN, y, "Sammanfattning")
    y -= 14
    canvas.setFont("Helvetica", 8)
    canvas.drawString(MARGIN, y, f"Delar: {len(design.parts)} · Monteringssteg: {len(steps)}")
    y -= 12
    canvas.drawString(
        MARGIN,
        y,
        f"Total konservativ bruttovikt: {design.total_weight_g / 1000:.2f} kg",
    )
    y -= 12
    heaviest = max(manual_plan.groups, key=lambda item: item.weight_g, default=None)
    if heaviest is not None:
        canvas.drawString(
            MARGIN,
            y,
            "Tyngsta rörliga grupp: "
            f"{heaviest.weight_g / 1000:.2f} kg · "
            f"maxmått {um_to_mm(heaviest.max_dimension_um)} mm",
        )
        y -= 12
    if assembly_space:
        y = _draw_wrapped_text(canvas, assembly_space.description(), MARGIN, y, max_chars=105)
        y = (
            _draw_wrapped_text(
                canvas,
                "Stöd underskåpen från första steget. Utrymmesmåtten gäller stommens trädelar. "
                "Montera eventuella vinklar före luckorna. Behåll stöden tills stommen är säkrad. "
                + (
                    "Se documents/luckprov.pdf för luckorna."
                    if workshop_profile
                    else "Se inspection/gangjarnsprov.txt för luckorna."
                )
                if getattr(design.spec.parameters, "door_hinge", None)
                else "Börja med botten på plan yta. "
                "Säkra varje lös rygg, avdelare och gavel mot tippning. "
                "Behåll stöden tills vinklarna är monterade och stommen är säkrad. "
                "Håll hjälputrustningen utanför de redovisade införingsbanorna.",
                MARGIN,
                y,
                max_chars=105,
            )
            - 6
        )
    unresolved = (
        ", ".join(manual_plan.unresolved_tool_ids)
        if manual_plan.unresolved_tool_ids
        else "Inga i den frysta verktygslistan"
    )
    canvas.drawString(
        MARGIN,
        y,
        "Hjälpmedlens specifikation: documents/installation.pdf"
        if workshop_profile
        else "Ej specificerade hjälpmedel: " + unresolved,
    )
    y -= 18
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(MARGIN, y, "Verktyg och hjälpmedel från AssemblyGraph")
    y -= 14
    canvas.setFont("Helvetica", 8)
    for tool_id in manual_plan.tool_ids:
        label, specified = ASSEMBLY_TOOL_CATALOG.get(tool_id, (tool_id, False))
        status = (
            "se installationsanvisningen"
            if workshop_profile
            else ("identifierat" if specified else "SPECIFIKATION KRÄVS")
        )
        canvas.drawString(MARGIN, y, f"{tool_id}: {label} – {status}")
        y -= 12
    if not manual_plan.tool_ids:
        canvas.drawString(MARGIN, y, "Inga verktygs-ID:n finns i AssemblyGraph.")
    _footer(
        canvas,
        f"Monteringsprofil {workshop_profile}"
        if workshop_profile
        else "Designgranskning – fysisk montering kräver separat arbetsberedning",
    )

    if standing_site:
        canvas.showPage()
        y = _header(canvas, "Monteringsplats före steg 1", identity)
        canvas.setFillColor(BLOCK if standing_site.state != "nominal_clear" else INK)
        canvas.setFont("Helvetica-Bold", 11)
        state_text = {
            "blocked": "Stående montering på angiven plats är blockerad.",
            "requires_measurement": "Mät monteringsplatsen före provmontage.",
            "nominal_clear": "Trädelarnas nominella rörelser ryms i de kontrollerade måtten.",
        }
        y = _draw_wrapped_text(canvas, state_text[standing_site.state], MARGIN, y, max_chars=78)
        canvas.setFillColor(INK)
        canvas.setFont("Helvetica", 10)
        y = _draw_wrapped_text(
            canvas,
            f"Trädelarnas högsta läge över stommens botten är "
            f"{um_to_mm(standing_site.minimum_height_from_base_um)} mm. "
            f"Framför stommen behövs {um_to_mm(standing_site.minimum_front_space_um)} mm "
            "för införingen. Arbetsutrymme tillkommer.",
            MARGIN,
            y - 10,
            max_chars=88,
        )
        if standing_site.envelope_top_margin_um is not None:
            y = _draw_wrapped_text(
                canvas,
                f"Marginal inom kundens angivna höjdmått: "
                f"{um_to_mm(standing_site.envelope_top_margin_um)} mm. "
                "Värdet är beräknat från monteringsrörelsen.",
                MARGIN,
                y - 4,
                max_chars=88,
            )
        for label, value in (
            ("Minsta takhöjd från golv enligt geometrin", standing_site.minimum_ceiling_height_um),
            ("Uppmätt takhöjd", standing_site.measured_ceiling_height_um),
            ("Uppmätt fritt utrymme framför stommen", standing_site.measured_front_space_um),
        ):
            measurement = f"{um_to_mm(value)} mm" if value is not None else "uppgift saknas"
            y = _draw_wrapped_text(canvas, f"{label}: {measurement}.", MARGIN, y - 4, max_chars=88)
        for issue in standing_site.issues:
            y = _draw_wrapped_text(canvas, issue["message"], MARGIN, y - 10, max_chars=88)
        for wall in standing_site.walls:
            if wall.required_reservation_um is not None:
                y = _draw_wrapped_text(
                    canvas,
                    f"{WALL_NAMES[wall.wall].capitalize()}: "
                    f"minsta nominella reservation {um_to_mm(wall.required_reservation_um)} mm.",
                    MARGIN,
                    y - 8,
                    max_chars=88,
                )
            observed = (
                um_to_mm(wall.measured_distance_um) + " mm"
                if wall.measured_distance_um is not None
                else "ej uppmätt"
            )
            planned = (
                um_to_mm(wall.reserved_um) + " mm" if wall.reserved_um is not None else "saknas"
            )
            y = _draw_wrapped_text(
                canvas,
                f"  Reservation: {planned}. Platsmätning till "
                f"väggytan bakom eventuell list: {observed}.",
                MARGIN,
                y - 4,
                max_chars=88,
            )
        _draw_wrapped_text(
            canvas,
            "Mät även fri plats framför möbeln för den angivna "
            "införingen samt utrymme för fixturer, händer och lyfthjälp.",
            MARGIN,
            y - 14,
            max_chars=88,
        )
        _footer(canvas, "Monteringsläge: stående på plats vid slutligt stomdatum")

    if not steps:
        return _finish(buffer, canvas)

    group_by_step = {group.step_id: group for group in manual_plan.groups}
    has_angles = bool(getattr(design, "trial_angles", ()))
    angle_pages_drawn = False
    for index, step in enumerate(steps or (None,), start=1):
        mounts = _assembly_step_door_mounts(design, step) if step is not None else ()
        if mounts and has_angles and not angle_pages_drawn:
            _draw_trial_angle_pages(canvas, design, identity, part_by_id, workshop_profile)
            angle_pages_drawn = True
        chunks = (
            ((),) if step is None else _assembly_part_chunks(step.part_ids, ASSEMBLY_PARTS_PER_PAGE)
        )
        for chunk_index, part_ids in enumerate(chunks, start=1):
            canvas.showPage()
            title = f"Monteringssteg {index} av {max(1, len(steps))}"
            continuation = f" · del {chunk_index} av {len(chunks)}" if len(chunks) > 1 else ""
            y = _header(
                canvas,
                title + continuation,
                identity,
            )
            if step is None:
                canvas.drawString(MARGIN, y, "Inga separata förbandssteg krävs.")
                _footer(canvas, "Följ alltid arbetsplatsens lyft-, kläm- och verktygsinstruktioner")
                continue
            chunk_parts = tuple(part_by_id[part_id] for part_id in part_ids)
            moving_part_ids = frozenset(step.moving_part_ids) & frozenset(part_ids)
            canvas.setFillColor(INK)
            canvas.setFont("Helvetica-Bold", 10)
            canvas.drawString(
                MARGIN,
                y,
                "Haka på luckan i öppet läge. Passa ihop gångjärn och platta på samma höjd."
                if mounts
                else "Monteringsbana: "
                + " -> ".join(segment.value for segment in step.motion_path)
                + " (högerhänt X/Y/Z-system)"
                + (
                    f" · Slaglängd {um_to_mm(travel[step.step_number])} mm"
                    if step.step_number in travel
                    else ""
                ),
            )
            y -= 18
            canvas.setFont("Helvetica", 8)
            canvas.drawString(MARGIN, y, f"Steg-ID: {step.step_id}")
            y -= 14
            canvas.setFont("Helvetica-Bold", 7.5)
            canvas.drawString(MARGIN, y, "Exakta part-ID:n")
            y -= 11
            y = _draw_part_id_table(
                canvas,
                chunk_parts,
                moving_part_ids,
                y,
            )
            canvas.setFont("Helvetica", 7)
            if mounts:
                for mount in mounts:
                    canvas.drawString(
                        MARGIN,
                        y,
                        "Luckinfästning: 2 gångjärn mellan "
                        f"{mount.door.semantic_key} och {mount.support.semantic_key}.",
                    )
                    y -= 12
            else:
                canvas.drawString(
                    MARGIN,
                    y,
                    f"AssemblyGraph-förband i steget: {len(step.joint_ids)}; "
                    "varje förband validerat exakt en gång.",
                )
                y -= 12
            group_plan = group_by_step[step.step_id]
            canvas.drawString(
                MARGIN,
                y,
                "Rörlig grupp: "
                f"{group_plan.weight_g / 1000:.2f} kg · "
                f"maxmått {um_to_mm(group_plan.max_dimension_um)} mm",
            )
            y -= 12
            people_text = (
                "minst två personer; slutligt antal och lyfthjälpmedel fastställs i lyftplan"
                if group_plan.requires_external_lift_plan
                else "en person enligt den konservativa MVP-gränsen; lokal riskbedömning krävs"
            )
            canvas.drawString(MARGIN, y, "Bemanning: " + people_text)
            y -= 12
            tools = ", ".join(step.tool_ids) if step.tool_ids else "Inga handverktyg angivna"
            canvas.drawString(MARGIN, y, "Verktyg: " + tools)
            y -= 12
            hardware_text = _assembly_step_hardware_text(design, step, retention_trust)
            y = _draw_wrapped_text(
                canvas,
                "Beslag: " + hardware_text,
                MARGIN,
                y,
                max_chars=118,
                leading=9,
            )
            canvas.setFillColor(MUTED)
            canvas.setFont("Helvetica", 6.5)
            canvas.drawString(
                MARGIN,
                y,
                "Para ihop borrbilderna rad för rad. Se tillverkarens anvisning för påhakningen."
                if mounts
                else "IN = inkommande grupp, gemensamt förskjuten motsatt monteringsriktningen; "
                "FIX = befintlig delgrupp.",
            )
            y -= 8
            if mounts:
                _draw_door_hinge_pairs(canvas, mounts[0], y)
            else:
                _draw_exploded_parts(
                    canvas,
                    chunk_parts,
                    moving_part_ids,
                    step.motion_path,
                    show_motion=True,
                    top=y,
                    height=245,
                )
            y -= 258
            if mounts:
                link = "https://shop.sugatsune.eu/product/j95-c24-0t/"
                label = "Sugatsunes monteringsbilder och filmer för J95-C24/0T"
                canvas.setFont("Helvetica", 8)
                canvas.setFillColor(ACCENT)
                canvas.drawString(MARGIN, y, label)
                right = MARGIN + canvas.stringWidth(label, "Helvetica", 8)
                canvas.linkURL(link, (MARGIN, y - 2, right, y + 9))
                y -= 16
            canvas.setFillColor(ACCENT)
            canvas.setFont("Helvetica-Bold", 8)
            canvas.drawString(MARGIN, y, "Kontrollpunkt")
            canvas.setFillColor(INK)
            canvas.setFont("Helvetica", 8)
            y = _draw_wrapped_text(canvas, step.checkpoint, MARGIN, y - 13, max_chars=105)
            y -= 5
            canvas.setFillColor(BLOCK)
            canvas.setFont("Helvetica-Bold", 8)
            canvas.drawString(MARGIN, y, "Kritiska varningar")
            y -= 12
            canvas.setFillColor(INK)
            canvas.setFont("Helvetica", 7)
            y = _draw_wrapped_text(
                canvas,
                "Klämrisk i monteringsriktningen: stöd och säkra delarna, "
                "och håll händer borta från förbandslinjen.",
                MARGIN,
                y,
                max_chars=118,
                leading=10,
            )
            if group_plan.requires_external_lift_plan:
                _draw_wrapped_text(
                    canvas,
                    "LYFTPLAN KRÄVS för hela den rörliga gruppen enligt konservativ "
                    "MVP-tröskel (grupp ≥20 kg eller gruppmått ≥1800 mm). Enskilda "
                    "delvarningar ersätter inte gruppens arbetsberedning.",
                    MARGIN,
                    y,
                    max_chars=118,
                    leading=10,
                )
            _footer(canvas, "Följ alltid arbetsplatsens lyft-, kläm- och verktygsinstruktioner")
    if has_angles and not angle_pages_drawn:
        _draw_trial_angle_pages(canvas, design, identity, part_by_id, workshop_profile)
    return _finish(buffer, canvas)


def _draw_door_hinge_pairs(canvas: Canvas, mount: DoorMount, top: float) -> None:
    """Show each real cup and its mating plate from the order's own drilling coordinates."""
    canvas.saveState()
    for i, (part, heading) in enumerate(
        ((mount.door, "Luckans baksida"), (mount.support, "Gavelns insida"))
    ):
        left = MARGIN + i * 245
        canvas.setFillColor(INK)
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(left, top - 14, heading)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(left, top - 28, part.semantic_key)
        for position, label, cy in ((2, "Övre", top - 87), (1, "Nedre", top - 184)):
            prefix = f"J95-{mount.door.instance_index + 1}-{position}-"
            holes = [
                h
                for h in mount.holes
                if h.part_id == part.part_id and h.feature_id.startswith(prefix)
            ]
            coords = [(h.origin.x_um if i == 0 else h.origin.y_um, h.origin.z_um) for h in holes]
            center_z = (max(z for _, z in coords) + min(z for _, z in coords)) / 2
            start_u = min(u for u, _ in coords)
            canvas.setStrokeColor(MUTED)
            canvas.setFillColor(INK)
            canvas.setFont("Helvetica-Bold", 8)
            canvas.drawString(left, cy + 27, f"{label} · {prefix[:-1]}")
            canvas.setStrokeColor(ACCENT)
            canvas.setLineWidth(1.3)
            for h, (u, z) in zip(holes, coords, strict=True):
                # Local detail magnified equally on both axes (one point per millimetre).
                assert h.dimensions.diameter_um is not None
                canvas.circle(
                    left + 58 + (u - start_u) / 1000,
                    cy + (z - center_z) / 1000,
                    h.dimensions.diameter_um / 2000,
                    fill=0,
                    stroke=1,
                )
    canvas.restoreState()


def _draw_trial_angle_pages(
    canvas: Canvas,
    design: Any,
    identity: str,
    part_by_id: dict[str, Any],
    workshop_profile: str | None,
) -> None:
    for start in range(0, len(design.trial_angles), 8):
        canvas.showPage()
        y = _header(canvas, "Fäst låsvinklarna efter stommonteringen", identity)
        canvas.setFont("Helvetica", 8)
        y = _draw_wrapped_text(
            canvas,
            (
                "Stöd stommen i monteringsjiggen. Varje listad GN 970-ALM-30-30-30-B "
                "monteras inne i facket mot de två markerade ytorna. Rikta vinkelns hål "
                "mot pilothålen. Montera två DIN 96 A4 5 x 16 mm, en i varje skänkel. "
                "Dra först båda löst, kontrollera fullt instick och anliggning innan "
                "åtdragning. "
                + (
                    "Använd föreskrivet moment i documents/installation.pdf."
                    if workshop_profile
                    else "Slutmoment, pilotdiameter och utdragskapacitet kräver prov."
                )
            ),
            MARGIN,
            y,
            max_chars=106,
        )
        for a in design.trial_angles[start : start + 8]:
            y -= 20
            canvas.setFont("Helvetica-Bold", 8)
            canvas.drawString(
                MARGIN,
                y,
                f"{part_by_id[a.upright_id].semantic_key} + "
                f"{part_by_id[a.horizontal_id].semantic_key} · {a.joint_id}",
            )
            canvas.setFont("Helvetica", 7)
            canvas.drawString(MARGIN, y - 12, f"Stående del: {a.upright_hole}")
            canvas.drawString(MARGIN, y - 23, f"Liggande del: {a.horizontal_hole}")
            y -= 25
        _footer(
            canvas,
            "Montering enligt documents/installation.pdf"
            if workshop_profile
            else "Provmontage · kontrollera åtkomst innan låsning och belastning",
        )


def assembly_readiness_json(
    design: Any,
    retention_trust: VerifiedRetentionTrust | None = None,
) -> bytes:
    """Return a machine-readable, fail-closed assembly review summary."""

    plan = _assembly_manual_plan(design)
    missing_requirements = [
        "named_assembly_safety_approver",
        "approved_local_work_preparation",
    ]
    if _verified_retention_trust(design, retention_trust) is None:
        missing_requirements.append("verified_adhesive_free_joint_retention")
    missing_requirements.extend(
        f"verified_cabinet_front_hardware:{part_id}"
        for part_id in _unresolved_front_hardware_part_ids(design)
    )
    missing_requirements.extend(
        f"approved_lift_plan:{group.step_id}"
        for group in plan.groups
        if group.requires_external_lift_plan
    )
    missing_requirements.extend(
        f"approved_tool_specification:{tool_id}" for tool_id in plan.unresolved_tool_ids
    )
    payload = {
        "schema_version": ASSEMBLY_READINESS_SCHEMA_VERSION,
        "design_hash": design.design_hash,
        "release_scope": "design_review",
        "customer_assembly_authorized": False,
        "physical_assembly_authorized": False,
        "requires_external_work_preparation": True,
        "missing_requirements": tuple(sorted(missing_requirements)),
        "groups": tuple(
            {
                "step_id": group.step_id,
                "moving_part_ids": group.moving_part_ids,
                "weight_g": group.weight_g,
                "bounds_um": group.bounds_um,
                "max_dimension_um": group.max_dimension_um,
                "minimum_people_floor": group.minimum_people_floor,
                "requires_external_lift_plan": group.requires_external_lift_plan,
            }
            for group in plan.groups
        ),
        "tools": tuple(
            {
                "tool_id": tool_id,
                "label": ASSEMBLY_TOOL_CATALOG.get(tool_id, (tool_id, False))[0],
                "specification_status": (
                    "IDENTIFIED"
                    if tool_id in ASSEMBLY_TOOL_CATALOG and ASSEMBLY_TOOL_CATALOG[tool_id][1]
                    else "EXTERNAL_SPECIFICATION_REQUIRED"
                ),
            }
            for tool_id in plan.tool_ids
        ),
    }
    return canonical_json_bytes(payload)


def _assembly_part_chunks(
    part_ids: tuple[str, ...],
    limit: int = ASSEMBLY_PARTS_PER_PAGE,
) -> tuple[tuple[str, ...], ...]:
    if limit <= 0:
        raise ValueError("assembly page part limit must be positive")
    if not part_ids:
        return ((),)
    return tuple(part_ids[offset : offset + limit] for offset in range(0, len(part_ids), limit))


def _draw_part_id_table(
    canvas: Canvas,
    parts: tuple[Any, ...],
    moving_part_ids: frozenset[str],
    y: float,
) -> float:
    row_height = 10
    column_width = (PAGE_WIDTH - 2 * MARGIN) / 2
    for index, part in enumerate(parts):
        column = index % 2
        row = index // 2
        canvas.setFont("Helvetica", 6.2)
        canvas.setFillColor(INK)
        canvas.drawString(
            MARGIN + column * column_width,
            y - row * row_height,
            f"{'IN ' if part.part_id in moving_part_ids else 'FIX '}"
            f"{part.semantic_key} · {part.part_id}",
        )
    rows = (len(parts) + 1) // 2
    return y - rows * row_height - 2


def _draw_wrapped_text(
    canvas: Canvas,
    value: str,
    x: float,
    y: float,
    *,
    max_chars: int,
    leading: float = 11,
) -> float:
    words = value.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    for line in lines:
        canvas.drawString(x, y, line)
        y -= leading
    return y


def _assembly_step_hardware(design: Any, step: Any) -> tuple[tuple[str, int], ...]:
    selected = set(step.joint_ids)
    quantities: Counter[str] = Counter()
    for joint in design.joints:
        if joint.joint_id in selected and joint.hardware_sku and joint.hardware_count:
            quantities[joint.hardware_sku] += joint.hardware_count
    return tuple(sorted(quantities.items()))


def _assembly_step_door_mounts(design: Any, step: Any) -> tuple[DoorMount, ...]:
    parameters = getattr(getattr(design, "spec", None), "parameters", None)
    if parameters is None or getattr(parameters, "door_hinge", None) != HINGE:
        return ()
    return tuple(
        mount
        for mount in door_mounts(design.parts, parameters)
        if mount.door.part_id in step.moving_part_ids
        and mount.door.part_id in step.part_ids
        and mount.support.part_id in step.part_ids
    )


def _assembly_step_hardware_text(
    design: Any,
    step: Any,
    retention_trust: VerifiedRetentionTrust | None = None,
) -> str:
    unresolved_fronts = set(_unresolved_front_hardware_part_ids(design)) & set(step.part_ids)
    if unresolved_fronts:
        count = len(_assembly_step_door_mounts(design, step))
        if count:
            return (
                f"{2 * count} × {HINGE}, {2 * count} × {PLATE}, {12 * count} × {SCREW}. "
                "Infästningen är ett typprov."
            )
        return "FRONT EJ MONTERINGSBAR: verifierat mekaniskt beslag och borrbild saknas"
    selected_joint_ids = set(step.joint_ids)
    selected_joints = tuple(
        joint for joint in design.joints if joint.joint_id in selected_joint_ids
    )
    retention_contracts = tuple(
        joint.retention
        for joint in selected_joints
        if getattr(joint, "retention", None) is not None
    )
    if retention_contracts and not dado_retention_evidence_missing(design):
        verified_trust = _verified_retention_trust(design, retention_trust)
        identities = ", ".join(
            sorted(
                {
                    f"{contract.system_id}@{contract.system_version}"
                    for contract in retention_contracts
                }
            )
        )
        if verified_trust is not None and all(
            verified_trust.matches_contract(contract) for contract in retention_contracts
        ):
            return (
                f"SERVERVERIFIERAT CERTIFIERARSIGNERAT RETENTIONSSYSTEM FÖR EXAKT "
                f"GENERATIONSSNAPSHOT: {identities}; certifierare {verified_trust.issuer_id} / "
                f"nyckel {verified_trust.key_id}; signerat evidens "
                f"{verified_trust.signed_evidence_id}, giltigt till "
                f"{verified_trust.signed_evidence_expires_at}; följ endast den "
                "checksum-bundna installationsinstruktionen. Kontrollera aktuell revokering och "
                "giltighet mot hämtade signerade originalbytes och det aktiverade registret före "
                "fysisk användning. Snapshoten auktoriserar inte fysisk montering eller kapning"
            )
        return (
            f"VERSIONSBUNDET RETENTIONSSYSTEM: {identities}; följ endast den "
            "checksum-bundna installationsinstruktionen. Källautenticitet fastställs inte "
            "av nuvarande MVP och fysisk montering är inte frisläppt av detta designbevis"
        )
    trial_count = sum(
        angle.joint_id in selected_joint_ids for angle in getattr(design, "trial_angles", ())
    )
    if trial_count:
        return (
            f"Passa in spåren i detta steg. Efter stängning: {trial_count} GN 970-vinklar "
            f"och {2 * trial_count} skruvar på fogarna i steget. Se beslagssidorna sist."
        )
    hardware = _assembly_step_hardware(design, step)
    if hardware:
        identifiers = ", ".join(f"{sku} × {quantity}" for sku, quantity in hardware)
        return (
            f"EJ VERIFIERAT BESLAG: {identifiers}; versionsbundet mekaniskt "
            "katalogbevis och borrbild saknas"
        )
    return (
        "Inga lösa beslag. Spårgeometrin visar lokalt upplag men är inte verifierad "
        "som permanent låsning"
    )


def _two_person_lift_parts(parts: tuple[Any, ...]) -> tuple[str, ...]:
    return tuple(
        part.part_id
        for part in parts
        if part.weight_g >= TWO_PERSON_WEIGHT_G
        or max(
            part.finished_size.width_um,
            part.finished_size.depth_um,
            part.finished_size.height_um,
        )
        >= TWO_PERSON_LENGTH_UM
    )


def _assembly_group_plan(part_by_id: dict[str, Any], step: Any) -> AssemblyGroupPlan:
    moving_ids = tuple(sorted(step.moving_part_ids))
    if not moving_ids:
        raise ValueError("assembly step has no moving group")
    try:
        parts = tuple(part_by_id[part_id] for part_id in moving_ids)
    except KeyError as exc:
        raise ValueError("assembly step references a missing moving part") from exc
    x0 = min(part.placement.x_um for part in parts)
    y0 = min(part.placement.y_um for part in parts)
    z0 = min(part.placement.z_um for part in parts)
    x1 = max(part.placement.x_um + part.finished_size.width_um for part in parts)
    y1 = max(part.placement.y_um + part.finished_size.depth_um for part in parts)
    z1 = max(part.placement.z_um + part.finished_size.height_um for part in parts)
    max_dimension_um = max(x1 - x0, y1 - y0, z1 - z0)
    weight_g = sum(part.weight_g for part in parts)
    requires_lift_plan = weight_g >= TWO_PERSON_WEIGHT_G or max_dimension_um >= TWO_PERSON_LENGTH_UM
    return AssemblyGroupPlan(
        step_id=step.step_id,
        moving_part_ids=moving_ids,
        weight_g=weight_g,
        bounds_um=(x0, y0, z0, x1, y1, z1),
        max_dimension_um=max_dimension_um,
        minimum_people_floor=2 if requires_lift_plan else 1,
        requires_external_lift_plan=requires_lift_plan,
    )


def _assembly_manual_plan(design: Any) -> AssemblyManualPlan:
    part_by_id = {part.part_id: part for part in design.parts}
    groups = tuple(_assembly_group_plan(part_by_id, step) for step in design.assembly_graph.steps)
    tool_ids = tuple(
        sorted({tool_id for step in design.assembly_graph.steps for tool_id in step.tool_ids})
    )
    unresolved = tuple(
        tool_id
        for tool_id in tool_ids
        if tool_id not in ASSEMBLY_TOOL_CATALOG or not ASSEMBLY_TOOL_CATALOG[tool_id][1]
    )
    return AssemblyManualPlan(
        groups=groups,
        tool_ids=tool_ids,
        unresolved_tool_ids=unresolved,
    )


def _direction_vector(direction: Any) -> tuple[int, int, int]:
    return {
        "+x": (1, 0, 0),
        "-x": (-1, 0, 0),
        "+y": (0, 1, 0),
        "-y": (0, -1, 0),
        "+z": (0, 0, 1),
        "-z": (0, 0, -1),
    }[str(getattr(direction, "value", direction))]


def _exploded_boxes(
    parts: Iterable[Any],
    moving_part_ids: frozenset[str],
    motion_path: tuple[Any, ...],
) -> tuple[ExplodedBox, ...]:
    values = tuple(parts)
    if not values:
        return ()
    available_ids = {part.part_id for part in values}
    if not moving_part_ids <= available_ids:
        raise ValueError("exploded moving group must be a subset of the rendered step parts")
    if not motion_path:
        raise ValueError("exploded motion path must contain at least one segment")
    motion_vectors = tuple(_direction_vector(direction) for direction in motion_path)
    largest_dimension = max(
        dimension
        for part in values
        for dimension in (
            part.finished_size.width_um,
            part.finished_size.depth_um,
            part.finished_size.height_um,
        )
    )
    gap_um = max(80_000, largest_dimension // 12)
    boxes: list[ExplodedBox] = []
    for part in values:
        moving = part.part_id in moving_part_ids
        # Assembly direction describes motion into the final position.  The
        # exploded start position is therefore one common offset in the exact
        # opposite direction, preserving incoming subassembly relationships.
        offset_x = -gap_um * sum(vector[0] for vector in motion_vectors) if moving else 0
        offset_y = -gap_um * sum(vector[1] for vector in motion_vectors) if moving else 0
        offset_z = -gap_um * sum(vector[2] for vector in motion_vectors) if moving else 0
        x0 = part.placement.x_um + offset_x
        y0 = part.placement.y_um + offset_y
        z0 = part.placement.z_um + offset_z
        boxes.append(
            ExplodedBox(
                part_id=part.part_id,
                semantic_key=part.semantic_key,
                moving=moving,
                bounds_um=(
                    x0,
                    y0,
                    z0,
                    x0 + part.finished_size.width_um,
                    y0 + part.finished_size.depth_um,
                    z0 + part.finished_size.height_um,
                ),
            )
        )
    return tuple(boxes)


def _project_point(x_um: int, y_um: int, z_um: int) -> tuple[float, float]:
    # Deterministic dimetric projection of the authoritative axis-aligned boxes.
    return (x_um - 0.58 * y_um, z_um + 0.24 * x_um + 0.18 * y_um)


def _box_points(box: ExplodedBox) -> tuple[tuple[float, float], ...]:
    x0, y0, z0, x1, y1, z1 = box.bounds_um
    return tuple(
        _project_point(x, y, z)
        for x, y, z in (
            (x0, y0, z0),
            (x1, y0, z0),
            (x1, y1, z0),
            (x0, y1, z0),
            (x0, y0, z1),
            (x1, y0, z1),
            (x1, y1, z1),
            (x0, y1, z1),
        )
    )


def _draw_exploded_parts(
    canvas: Canvas,
    parts: Iterable[Any],
    moving_part_ids: frozenset[str],
    motion_path: tuple[Any, ...],
    *,
    top: float,
    height: float,
    show_motion: bool = True,
) -> None:
    boxes = _exploded_boxes(parts, moving_part_ids, motion_path)
    if not boxes:
        return
    projected = tuple((box, _box_points(box)) for box in boxes)
    min_x = min(point[0] for _, points in projected for point in points)
    max_x = max(point[0] for _, points in projected for point in points)
    min_y = min(point[1] for _, points in projected for point in points)
    max_y = max(point[1] for _, points in projected for point in points)
    available_width = PAGE_WIDTH - 2 * MARGIN - 20
    scale = min(
        available_width / max(1, max_x - min_x),
        (height - 18) / max(1, max_y - min_y),
    )
    left = MARGIN + 10
    bottom = top - height

    def page_point(point: tuple[float, float]) -> tuple[float, float]:
        return (
            left + (point[0] - min_x) * scale,
            bottom + 8 + (point[1] - min_y) * scale,
        )

    faces = (
        ((0, 1, 5, 4), HexColor("#dcece4")),
        ((1, 2, 6, 5), HexColor("#b9d7c7")),
        ((4, 5, 6, 7), HexColor("#edf6f1")),
    )
    canvas.saveState()
    canvas.setLineWidth(0.55)
    for box, points in sorted(
        projected,
        key=lambda item: sum(point[1] for point in item[1]) / len(item[1]),
    ):
        mapped = tuple(page_point(point) for point in points)
        for indices, fill in faces:
            path = canvas.beginPath()
            first_x, first_y = mapped[indices[0]]
            path.moveTo(first_x, first_y)
            for point_index in indices[1:]:
                point_x, point_y = mapped[point_index]
                path.lineTo(point_x, point_y)
            path.close()
            canvas.setFillColor(fill)
            canvas.setStrokeColor(ACCENT)
            canvas.drawPath(path, stroke=1, fill=1)
        label_x = sum(point[0] for point in mapped) / len(mapped)
        label_y = sum(point[1] for point in mapped) / len(mapped)
        canvas.setFillColor(BLOCK if box.moving else INK)
        canvas.setFont("Helvetica-Bold", 5.5)
        prefix = "IN " if box.moving else ""
        canvas.drawCentredString(label_x, label_y, prefix + box.semantic_key)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 6)
    canvas.drawRightString(
        PAGE_WIDTH - MARGIN,
        bottom,
        "Monteringsbana "
        + " -> ".join(str(getattr(direction, "value", direction)) for direction in motion_path)
        if show_motion
        else "Placering vid stängd lucka",
    )
    canvas.restoreState()


def label_grain(parts: Iterable[Any]) -> dict[str, str]:
    names = {"X": "Fiber längs U", "Y": "Fiber längs V", "NONE": "Ingen fiberriktning"}
    return {part.part_id: names[part.grain_direction] for part in parts}


def labels_pdf(
    design: Any, *, part_ids: set[str] | None = None, grain_axes: dict[str, str] | None = None
) -> bytes:
    """Part labels. `grain_axes` adds the order revision and grain for a furniture package."""
    buffer, canvas = _canvas()
    selected = [p for p in design.parts if part_ids is None or p.part_id in part_ids]
    label_width = (PAGE_WIDTH - 2 * MARGIN - 12) / 2
    label_height = 112
    for index, part in enumerate(sorted(selected, key=lambda item: item.part_id)):
        slot = index % 8
        if slot == 0 and index:
            _footer(canvas, "Etiketter – verifiera del-ID före bearbetning och montering")
            canvas.showPage()
        column = slot % 2
        row = slot // 2
        x = MARGIN + column * (label_width + 12)
        y = PAGE_HEIGHT - MARGIN - (row + 1) * label_height
        canvas.setStrokeColor(HexColor("#aab5ae"))
        canvas.rect(x, y, label_width, label_height - 8)
        canvas.setFillColor(INK)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawString(x + 8, y + label_height - 25, part.semantic_key)
        canvas.setFont("Helvetica", 6.5)
        canvas.drawString(x + 8, y + label_height - 39, part.part_id)
        width, depth, height = _part_dimensions(part)
        dimensions = f"{width:g} × {depth:g} × {height:g} mm"
        if grain_axes is not None:
            # Like the part drawing and cut list, use U/V in the broad face and T normal to it.
            dim = part.finished_size
            xyz = (dim.width_um, dim.depth_um, dim.height_um)
            normal = {"left": 0, "right": 0, "front": 1, "back": 1, "top": 2, "bottom": 2}[
                part.a_side.value
            ]
            u, v = (d for i, d in enumerate(xyz) if i != normal)
            dimensions = f"U/V/T {um_to_mm(u)} / {um_to_mm(v)} / {um_to_mm(xyz[normal])} mm"
        canvas.drawString(x + 8, y + label_height - 52, dimensions)
        canvas.drawString(
            x + 8,
            y + label_height - 65,
            f"{part.material_id}@{part.material_version}"
            + ("" if grain_axes is not None else f" · design {design.design_hash[:12]}"),
        )
        if grain_axes is not None:
            canvas.drawString(x + 8, y + label_height - 93, f"design {design.design_hash[:12]}")
            canvas.setFont("Helvetica-Bold", 7)
            canvas.drawString(
                x + 8,
                y + label_height - 80,
                f"Revision {design.spec.revision} · {grain_axes[part.part_id]}",
            )
            front = (
                "U-min" if normal == 0 else "V-min" if normal == 2
                else "A" if part.a_side.value == "front" else "B"
            )
            canvas.setFont("Helvetica", 6.5)
            canvas.drawString(
                x + 8, y + 7, f"Front {front} · A {part.a_side.value} · B {part.b_side.value}"
            )
        widget = qr.QrCodeWidget(_label_qr_payload(design.design_hash, part.part_id))
        bounds = widget.getBounds()
        # 30 mm on workshop labels, so a phone reads it from a printed sheet.
        size = 54 if grain_axes is None else 85
        drawing = Drawing(
            size,
            size,
            transform=[size / (bounds[2] - bounds[0]), 0, 0, size / (bounds[3] - bounds[1]), 0, 0],
        )
        drawing.add(widget)
        renderPDF.draw(drawing, canvas, x + label_width - size - 10, y + 9)
    _footer(canvas, "Etiketter – verifiera del-ID före bearbetning och montering")
    return _finish(buffer, canvas)


def _label_qr_payload(design_hash: str, part_id: str) -> str:
    """Bind a physical label to the immutable design and exact instance."""

    return f"custombuild:part:{design_hash}:{part_id}:001"


def _rule_threshold_label(evaluation: Any) -> str:
    rule_id = str(evaluation.rule_id).upper()
    if rule_id == "CB-TIP-001":
        return "minimikrav"
    if rule_id == "CB-JOINT-001":
        return "verifierad lokal kapacitet"
    if any(token in rule_id for token in ("DEFLECTION", "BENDING", "STABILITY")):
        return "högsta tillåtna"
    if any(token in rule_id for token in ("HARDWARE", "SUPPORT")):
        return "kravvärde"
    return "gränsvärde"


def validation_report_pdf(rule_report: Any, dfm_report: Any | None = None) -> bytes:
    buffer, canvas = _canvas()
    y = _header(
        canvas,
        "Valideringsrapport",
        "Deterministisk screening och DFM – inte produktcertifiering",
    )
    canvas.setFont("Helvetica-Bold", 11)
    status = str(getattr(rule_report.overall_status, "value", rule_report.overall_status))
    canvas.setFillColor(_status_color(status))
    canvas.drawString(MARGIN, y, f"Konstruktionsstatus: {status}")
    y -= 22
    for evaluation in rule_report.evaluations:
        if y < 90:
            canvas.showPage()
            y = _header(canvas, "Valideringsrapport", "Fortsättning")
        item_status = str(getattr(evaluation.status, "value", evaluation.status))
        canvas.setFillColor(_status_color(item_status))
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawString(MARGIN, y, f"{evaluation.rule_id} · {item_status} · {evaluation.title}")
        y -= 12
        canvas.setFillColor(INK)
        canvas.setFont("Helvetica", 7)
        canvas.drawString(
            MARGIN + 8,
            y,
            f"Beräknat {evaluation.calculated_value} {evaluation.unit}; "
            f"{_rule_threshold_label(evaluation)} {evaluation.allowed_value}",
        )
        y -= 18
    if dfm_report is not None:
        canvas.setFont("Helvetica-Bold", 10)
        canvas.setFillColor(INK)
        canvas.drawString(MARGIN, y, "DFM")
        y -= 14
        for issue in getattr(dfm_report, "issues", ()):
            canvas.setFont("Helvetica", 7)
            canvas.setFillColor(
                _status_color(str(getattr(issue.severity, "value", issue.severity)))
            )
            canvas.drawString(MARGIN, y, f"{issue.code}: {issue.message}"[:120])
            y -= 11
    _footer(canvas, "BLOCK måste åtgärdas innan frisläppning")
    return _finish(buffer, canvas)


def qa_protocol_pdf(design: Any) -> bytes:
    buffer, canvas = _canvas()
    y = _header(canvas, "QA- och mätprotokoll", f"Designhash {design.design_hash}")
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(
        MARGIN,
        y,
        "Tomma fält är avsiktliga. Ingen del eller mätning är förhandsgodkänd.",
    )
    y -= 18
    canvas.setFont("Helvetica", 8)
    for part in sorted(design.parts, key=lambda item: item.semantic_key):
        if y < 80:
            _footer(canvas, "Fyll i mätvärde, resultat, signatur och datum efter kontroll")
            canvas.showPage()
            y = _header(canvas, "QA- och mätprotokoll", "Fortsättning")
        width, depth, height = _part_dimensions(part)
        canvas.setFillColor(INK)
        canvas.drawString(MARGIN, y, part.part_id[:26])
        canvas.drawString(250, y, f"{width:g} × {depth:g} × {height:g} mm")
        y -= 11
        canvas.setFillColor(MUTED)
        canvas.drawString(MARGIN + 14, y, "Mätt B/D/H: ______ / ______ / ______ mm")
        canvas.drawString(300, y, "Resultat: __________")
        canvas.drawString(420, y, "Sign./datum: ______________")
        y -= 17
    _footer(canvas, "Fyll i mätvärde, resultat, signatur och datum efter kontroll")
    return _finish(buffer, canvas)


def _status_color(status: str) -> Any:
    return (
        BLOCK if status.upper() == "BLOCK" else WARNING if status.upper() == "WARNING" else ACCENT
    )
