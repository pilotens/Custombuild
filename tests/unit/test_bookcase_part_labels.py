"""The printed label identifies one part of one saved bookcase revision."""

import io
import json
from pathlib import Path

import pytest
from custombuild_domain.furniture import FurnitureWorkspace
from custombuild_domain.furniture_engine import build_furniture
from custombuild_manufacturing.adapters import adapt_design_result
from custombuild_worker import documents
from custombuild_worker.bookcase_readback import verify_part_labels
from pypdf import PdfReader

EXAMPLE = Path("examples/furniture/bookcase-walnut-base-700.json")


def test_every_part_has_one_revision_bound_label_and_qr(monkeypatch):
    data = json.loads(EXAMPLE.read_bytes())
    data["design"]["revision"] = 3
    result = build_furniture(FurnitureWorkspace.model_validate(data).design)
    encoded = []
    widget = documents.qr.QrCodeWidget

    def record(value):
        encoded.append(value)
        return widget(value)

    monkeypatch.setattr(documents.qr, "QrCodeWidget", record)
    grain = documents.label_grain(adapt_design_result(result).parts)
    payload = documents.labels_pdf(result, grain_axes=grain)
    assert sorted(encoded) == sorted(
        f"custombuild:part:{result.design_hash}:{p.part_id}:001" for p in result.parts
    )
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(payload)).pages)
    for part in result.parts:
        assert text.count(part.part_id) == 1
    assert text.count("Revision 3 · Fiber längs V") + text.count(
        "Revision 3 · Fiber längs U"
    ) + text.count("Revision 3 · Ingen fiberriktning") == len(result.parts)
    verify_part_labels(result, payload, "Revision 3 ")
    with pytest.raises(ValueError, match="etiketterna"):
        verify_part_labels(result, payload, "Revision 4 ")
    door = next(p.part_id for p in result.parts if p.semantic_key == "cabinet-front-2")
    with pytest.raises(ValueError, match="etiketterna"):
        verify_part_labels(
            result,
            documents.labels_pdf(result, part_ids={door}, grain_axes=grain),
            "Revision 3 ",
        )
