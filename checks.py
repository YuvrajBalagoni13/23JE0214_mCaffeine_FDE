from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any

_CURRENCY_PREFIX_RE = re.compile(r"^\s*(?:rs\.?|inr|₹)\s*", re.IGNORECASE)
_MONEY_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def parse_money(value: Any) -> Decimal | None:
    """Parse currency strings like '₹1,24,500.00', 'Rs. 124500', 'INR 1,24,500', '124,500' into Decimal."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, (int, float)):
        try:
            d = Decimal(str(value))
            return d if d.is_finite() else None
        except InvalidOperation:
            return None

    text = str(value).strip()
    if not text:
        return None
    # Strip currency label/symbol once from the start, then remove Indian/standard grouping commas.
    text = _CURRENCY_PREFIX_RE.sub("", text).strip()
    text = text.replace(",", "").replace(" ", "")
    if not _MONEY_NUM_RE.match(text):
        return None
    try:
        d = Decimal(text)
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def parse_date(value: Any) -> date | None:
    """Parse ISO or day-month-year date strings ('15-11-2026', '15/11/2026', '20.11.2026', '15 Nov 2026')."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = " ".join(str(value).strip().split())
    if not text:
        return None

    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def validate_po(
    header: dict[str, Any],
    line_items: list[dict[str, Any]],
    duplicate_exists: bool = False,
) -> dict[str, Any]:
    """Run all server-side PO checks and return per-field + per-line errors for UI highlighting."""
    field_errors: dict[str, str] = {}
    line_errors: list[dict[str, str]] = [{} for _ in line_items]

    po_number = str(header.get("po_number") or "").strip()
    if not po_number:
        field_errors["po_number"] = "PO number is required"
    elif duplicate_exists:
        field_errors["po_number"] = "PO number already exists"

    raw_date = header.get("po_date")
    if raw_date is None or str(raw_date).strip() == "":
        field_errors["po_date"] = "PO date is required"
    elif parse_date(raw_date) is None:
        field_errors["po_date"] = "Invalid PO date"

    vendor_name = str(header.get("vendor_name") or "").strip()
    if not vendor_name:
        field_errors["vendor_name"] = "Vendor name is required"

    raw_total = header.get("total_amount")
    doc_total = parse_money(raw_total)
    if raw_total is None or str(raw_total).strip() == "":
        field_errors["total_amount"] = "PO total is required"
    elif doc_total is None:
        field_errors["total_amount"] = "PO total must be a valid number"
    elif doc_total <= Decimal("0"):
        field_errors["total_amount"] = "PO total must be greater than zero"

    calculated_total: Decimal | None = None
    all_lines_have_totals = len(line_items) > 0

    for idx, item in enumerate(line_items):
        row_err = line_errors[idx]

        qty = parse_money(item.get("quantity"))
        if item.get("quantity") is None or str(item.get("quantity")).strip() == "":
            row_err["quantity"] = "Quantity is required"
        elif qty is None or qty <= Decimal("0"):
            row_err["quantity"] = "Quantity must be positive"

        price = parse_money(item.get("unit_price"))
        if item.get("unit_price") is None or str(item.get("unit_price")).strip() == "":
            row_err["unit_price"] = "Unit price is required"
        elif price is None or price <= Decimal("0"):
            row_err["unit_price"] = "Unit price must be positive"

        lt = parse_money(item.get("line_total"))
        if item.get("line_total") is None or str(item.get("line_total")).strip() == "":
            row_err["line_total"] = "Line total is required"
            all_lines_have_totals = False
        elif lt is None or lt <= Decimal("0"):
            row_err["line_total"] = "Line total must be positive"
            all_lines_have_totals = False

        if qty is not None and qty > 0 and price is not None and price > 0 and lt is not None:
            expected = qty * price
            if abs(expected - lt) > Decimal("1.00"):
                row_err["line_total"] = (
                    f"Line total ({lt:.2f}) does not match qty × unit price ({expected:.2f})"
                )

    totals_match: bool | None = None
    po_math_message: str | None = None

    if not line_items:
        # Never pass silently when there are no line items.
        po_math_message = "Line items not checked"
        field_errors["line_items"] = "Line items not checked (add at least one line item)"
    elif all_lines_have_totals:
        calculated_total = sum(
            (parse_money(item.get("line_total")) or Decimal("0")) for item in line_items
        )
        if doc_total is not None:
            if abs(calculated_total - doc_total) <= Decimal("1.00"):
                totals_match = True
            else:
                totals_match = False
                po_math_message = (
                    f"PO total ({doc_total:.2f}) does not match sum of line items ({calculated_total:.2f})"
                )
                field_errors["total_amount"] = po_math_message

    has_line_errors = any(bool(err) for err in line_errors)
    passed = (not field_errors) and (not has_line_errors) and (totals_match is True)

    return {
        "passed": passed,
        "field_errors": field_errors,
        "line_errors": line_errors,
        "calculated_total": f"{calculated_total:.2f}" if calculated_total is not None else None,
        "document_total": f"{doc_total:.2f}" if doc_total is not None else None,
        "totals_match": totals_match,
        "po_math_message": po_math_message,
    }
