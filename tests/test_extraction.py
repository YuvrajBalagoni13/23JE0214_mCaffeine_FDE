from pathlib import Path
from unittest.mock import patch
import httpx
import pdfplumber

from checks import validate_po
from extraction import (
    MAX_OCR_IMAGE_BYTES,
    MAX_OCR_PAGES,
    _render_page_to_jpeg,
    extract_po_from_pdf,
    is_text_readable,
)

SAMPLES = Path(__file__).resolve().parent.parent / "samples"

SAMPLE_4_OCR_TEXT = (
    "PEP BRANDS\tPURCHASE ORDER\t\r\n"
    "Procurement Department\tOriginal for Vendor\t\r\n"
    "Purchase Order No.\tOrder Date\tCurrency\t\r\n"
    "PO-2026-005\t22/11/2026\tINR (Rs.)\t\r\n"
    "SUPPLIER\tDELIVER TO\t\r\n"
    "Green Leaf Naturals\tPEP Brands - Bhiwandi Warehouse\t\r\n"
    "14 Industrial Estate, Phase II\tGala 21, Rajlaxmi Complex, Kalher\t\r\n"
    "Baddi, Himachal Pradesh 173205\tBhiwandi, Thane 421302\t\r\n"
    "GSTIN 02AAGFG5521K1ZQ\tPayment terms: 30 days from GRN\t\r\n"
    "Sr.\tItem Code\tItem Description\tQty\tRate (Rs.)\tAmount (Rs.)\t\r\n"
    "1\tHY-305\tNiacinamide Face Toner 150ml\t600\t88.00\t52,800.00\t\r\n"
    "2\tHY-311\tCeramide Moisturiser 50g\t450\t132.00\t59,400.00\t\r\n"
    "MC-042\tCoffee Lip Balm 4.5g\t1,200\t28.50\t34,200.00\t\r\n"
    "4\tHY-320\tHyaluronic Sheet Mask 25ml\t1,000\t45.00\t45,000.00\t\r\n"
    "Amount in words: Rupees One Lakh Ninety-One Thousand Four Hundred Only\tGrand Total\tRs. 1,91,400.00\t\r\n"
    "Notes:\t\r\n"
    "1. Quote the Purchase Order No. on every invoice and delivery challan.\t\r\n"
)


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


def test_sample_4_garbled_falls_back_to_manual_when_ocr_unavailable(monkeypatch):
    monkeypatch.delenv("OCR_SPACE_API_KEY", raising=False)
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


def test_sample_4_garbled_uses_ocr_fallback_and_parses_boxed_template(monkeypatch):
    monkeypatch.setenv("OCR_SPACE_API_KEY", "dummy-key")

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "IsErroredOnProcessing": False,
                "ParsedResults": [{"ParsedText": SAMPLE_4_OCR_TEXT}],
            }

    with patch("extraction.httpx.post", return_value=FakeResp()) as mock_post:
        res = extract_po_from_pdf(_read_sample("sample_4_garbled.pdf"))

    assert mock_post.call_count == 1
    assert res["readable"] is True
    assert res["extraction_method"] == "ocr"
    assert res["message"] == "Read with OCR : review & verify every field"
    assert res["fields"] == {
        "po_number": "PO-2026-005",
        "po_date": "2026-11-22",
        "vendor_name": "Green Leaf Naturals",
        "total_amount": "191400.00",
    }
    assert len(res["line_items"]) == 4
    assert res["line_items"][0] == {
        "sku": "HY-305",
        "description": "Niacinamide Face Toner 150ml",
        "quantity": "600.00",
        "unit_price": "88.00",
        "line_total": "52800.00",
    }
    assert res["line_items"][2] == {
        "sku": "MC-042",
        "description": "Coffee Lip Balm 4.5g",
        "quantity": "1200.00",
        "unit_price": "28.50",
        "line_total": "34200.00",
    }
    checks = validate_po(res["fields"], res["line_items"])
    assert checks["passed"] is True
    assert checks["calculated_total"] == "191400.00"


def test_ocr_fallback_timeout_returns_manual(monkeypatch):
    monkeypatch.setenv("OCR_SPACE_API_KEY", "dummy-key")
    with patch("extraction.httpx.post", side_effect=httpx.TimeoutException("timed out")):
        res = extract_po_from_pdf(_read_sample("sample_4_garbled.pdf"))
    assert res["readable"] is False
    assert res["extraction_method"] == "manual"


def test_render_page_to_jpeg_under_1mb_and_max_pages():
    assert MAX_OCR_PAGES == 3
    with pdfplumber.open(SAMPLES / "sample_4_garbled.pdf") as pdf:
        jpg = _render_page_to_jpeg(pdf.pages[0])
    assert jpg.startswith(b"\xff\xd8")
    assert len(jpg) <= MAX_OCR_IMAGE_BYTES


def test_garbled_text_detector_rejects_short_or_junk():
    ok_short, _ = is_text_readable("hi")
    assert ok_short is False

    ok_no_anchors, _ = is_text_readable("This is a plain paragraph without any invoice fields or numbers.")
    assert ok_no_anchors is False
