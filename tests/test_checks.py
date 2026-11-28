from datetime import date
from decimal import Decimal

from checks import parse_date, parse_money, validate_po


def test_parse_money_variants():
    expected = Decimal("124500")
    for raw in ("Rs. 124500", "₹1,24,500.00", "INR 1,24,500", "124,500", 124500, "124500.00"):
        assert parse_money(raw) == expected

    assert parse_money("") is None
    assert parse_money(None) is None
    assert parse_money("abc") is None
    assert parse_money(True) is None


def test_parse_date_variants():
    expected = date(2026, 11, 15)
    for raw in ("15-11-2026", "15/11/2026", "15.11.2026", "15 Nov 2026", "2026-11-15"):
        assert parse_date(raw) == expected

    assert parse_date("") is None
    assert parse_date("not-a-date") is None


def test_validate_po_passing_and_tolerance():
    header = {
        "po_number": "PO-2026-100",
        "po_date": "15-11-2026",
        "vendor_name": "ABC Industries",
        "total_amount": "₹1,24,500.50",
    }
    items = [
        {"sku": "MC-001", "description": "Item 1", "quantity": "500", "unit_price": "120", "line_total": "60000.00"},
        {"sku": "MC-014", "description": "Item 2", "quantity": "300", "unit_price": "95", "line_total": "28500.00"},
        {"sku": "HY-203", "description": "Item 3", "quantity": "200", "unit_price": "180", "line_total": "36000.00"},
    ]
    res = validate_po(header, items)
    assert res["passed"] is True
    assert res["totals_match"] is True
    assert res["field_errors"] == {}


def test_validate_po_line_math_and_po_math_failures():
    header = {
        "po_number": "PO-2026-101",
        "po_date": "20-11-2026",
        "vendor_name": "XYZ Cosmetics LLP",
        "total_amount": "INR 1,42,500.00",
    }
    items = [
        {"sku": "MC-001", "quantity": "500", "unit_price": "120", "line_total": "60500.00"},  # off by 500
        {"sku": "MC-014", "quantity": "300", "unit_price": "95", "line_total": "28500.00"},
        {"sku": "HY-203", "quantity": "200", "unit_price": "180", "line_total": "36000.00"},
    ]
    res = validate_po(header, items)
    assert res["passed"] is False
    assert "line_total" in res["line_errors"][0]
    assert "total_amount" in res["field_errors"]
    assert res["totals_match"] is False


def test_validate_po_empty_line_items_and_duplicate():
    header = {
        "po_number": "PO-2026-001",
        "po_date": "2026-11-15",
        "vendor_name": "ABC Industries",
        "total_amount": "1000.00",
    }
    res = validate_po(header, [], duplicate_exists=True)
    assert res["passed"] is False
    assert res["po_math_message"] == "Line items not checked"
    assert "line_items" in res["field_errors"]
    assert res["field_errors"]["po_number"] == "PO number already exists"


def test_validate_po_non_positive_numbers():
    header = {
        "po_number": "PO-2026-102",
        "po_date": "2026-11-15",
        "vendor_name": "ABC Industries",
        "total_amount": "0",
    }
    items = [
        {"sku": "MC-001", "quantity": "-5", "unit_price": "0", "line_total": "100"},
    ]
    res = validate_po(header, items)
    assert res["passed"] is False
    assert "total_amount" in res["field_errors"]
    assert "quantity" in res["line_errors"][0]
    assert "unit_price" in res["line_errors"][0]
