from pathlib import Path

from checks import validate_po
from extraction import extract_po_from_pdf, is_text_readable

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def _read_sample(name: str) -> bytes:
    return (SAMPLES / name).read_bytes()


def test_sample_1_digital_extraction_and_checks():
    res = extract_po_from_pdf(_read_sample("sample_1_digital.pdf"))
    assert res["readable"] is True
    assert res["extraction_method"] == "text_layer"
    assert res["fields"] == {
        "po_number": "PO-2026-001",
        "po_date": "2026-11-15",
        "vendor_name": "ABC Industries",
        "total_amount": "254200.00",
    }
    assert len(res["line_items"]) == 5
    # Verify wrapped description on row 4 (MC-027) is preserved completely.
    assert res["line_items"][3] == {
        "sku": "MC-027",
        "description": "Coffee Body Scrub with Arabica Extract and Walnut Shell 250g",
        "quantity": "150.00",
        "unit_price": "210.00",
        "line_total": "31500.00",
    }
    checks = validate_po(res["fields"], res["line_items"])
    assert checks["passed"] is True
    assert checks["calculated_total"] == "254200.00"


def test_sample_2_mismatch_flags_po_math():
    res = extract_po_from_pdf(_read_sample("sample_2_mismatch.pdf"))
    assert res["readable"] is True
    assert res["extraction_method"] == "text_layer"
    assert res["fields"] == {
        "po_number": "PO-2026-003",
        "po_date": "2026-11-20",
        "vendor_name": "XYZ Cosmetics LLP",
        "total_amount": "142500.00",
    }
    assert len(res["line_items"]) == 3
    checks = validate_po(res["fields"], res["line_items"])
    assert checks["passed"] is False
    assert checks["totals_match"] is False
    assert checks["calculated_total"] == "124500.00"
    assert checks["document_total"] == "142500.00"
    assert "total_amount" in checks["field_errors"]


def test_sample_3_resent_matches_po_2026_001():
    res = extract_po_from_pdf(_read_sample("sample_3_resent.pdf"))
    assert res["readable"] is True
    assert res["extraction_method"] == "text_layer"
    assert res["fields"]["po_number"] == "PO-2026-001"
    assert res["fields"]["po_date"] == "2026-11-15"
    assert res["fields"]["vendor_name"] == "ABC Industries"
    assert res["fields"]["total_amount"] == "254200.00"
    assert len(res["line_items"]) == 5
    checks = validate_po(res["fields"], res["line_items"], duplicate_exists=True)
    assert checks["passed"] is False
    assert checks["field_errors"]["po_number"] == "PO number already exists"


def test_sample_4_garbled_detected_as_unreadable():
    res = extract_po_from_pdf(_read_sample("sample_4_garbled.pdf"))
    assert res["readable"] is False
    assert res["extraction_method"] == "manual"
    assert res["fields"] == {
        "po_number": None,
        "po_date": None,
        "vendor_name": None,
        "total_amount": None,
    }
    assert res["line_items"] == []
    assert "manually" in res["message"].lower()


def test_garbled_text_detector_rejects_short_or_junk():
    ok_short, _ = is_text_readable("hi")
    assert ok_short is False

    ok_no_anchors, _ = is_text_readable("This is a plain paragraph without any invoice fields or numbers.")
    assert ok_no_anchors is False
