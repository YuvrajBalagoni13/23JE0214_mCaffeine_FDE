import io
import re
from typing import Any
import pdfplumber

from checks import parse_date, parse_money

# Characters expected in normal English/Indian PO text layers.
_ALLOWED_NON_ALNUM = set(".,:/-#()|₹&+%*'\"_[] \t\r\n")

_PO_NUM_RE = re.compile(
    r"(?:Purchase\s+Order\s+No\.?|PO\s*Number|P\.?\s*O\.?\s*#|Order\s+No\.?)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-_/]+)",
    re.IGNORECASE,
)
_PO_DATE_RE = re.compile(
    r"(?:PO\s*Date|Order\s*Date)\s*[:\-]?\s*(\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
    re.IGNORECASE,
)
_VENDOR_INLINE_RE = re.compile(
    r"(?:Vendor|Supplier)\s*[:\-]\s*(.+?)(?=\s+(?:Delivery|Deliver\s+To|Payment|Ship\s+To|PO\s*Date|Order\s*Date)\s*[:\-]|$)",
    re.IGNORECASE,
)
_TOTAL_RE = re.compile(
    r"(?:PO\s+TOTAL|Grand\s+Total|Total\s+Amount)\s*[:\-]?\s*((?:₹|Rs\.?|INR)?\s*[\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_TABLE_HEADER_RE = re.compile(
    r"(?:SKU|Item\s+Code).*(?:Description|Item\s+Description).*(?:Qty|Quantity).*(?:Amount|Total)",
    re.IGNORECASE,
)
_TABLE_END_RE = re.compile(
    r"^(?:PO\s+TOTAL|Grand\s+Total|Total\s+Amount|Amount\s+in\s+words|Terms\s*:|Notes\s*:|Authorised\s+Signatory)",
    re.IGNORECASE,
)
# Matches: [optional Sr] <SKU> <Description> <Qty> <UnitPrice> <Amount>
_LINE_ROW_RE = re.compile(
    r"^(?:(?P<sr>\d+)\s+)?(?P<sku>[A-Za-z]{1,6}[-_]\d{1,6}|[A-Za-z0-9\-_]{2,20})\s+"
    r"(?P<desc>.+?)\s+"
    r"(?P<qty>\d+(?:,\d{2,3})*(?:\.\d+)?)\s+"
    r"(?P<price>(?:₹|Rs\.?|INR)?\s*\d[\d,]*(?:\.\d{1,2})?)\s+"
    r"(?P<amount>(?:₹|Rs\.?|INR)?\s*\d[\d,]*(?:\.\d{1,2})?)$",
    re.IGNORECASE,
)


def is_text_readable(text: str) -> tuple[bool, str]:
    """Check character quality and PO domain anchors to reject scanned or garbled text layers."""
    if not text or len(text.strip()) < 20:
        return False, "PDF text could not be read automatically. Please enter details manually."

    non_ws = [ch for ch in text if not ch.isspace()]
    if not non_ws:
        return False, "PDF text could not be read automatically. Please enter details manually."

    alnum_count = sum(1 for ch in non_ws if ch.isascii() and ch.isalnum())
    junk_count = sum(
        1 for ch in non_ws if not (ch.isascii() and ch.isalnum()) and ch not in _ALLOWED_NON_ALNUM
    )

    alnum_ratio = alnum_count / len(non_ws)
    junk_ratio = junk_count / len(non_ws)

    if junk_ratio > 0.08 or alnum_ratio < 0.55:
        return False, "PDF text appears garbled and could not be read automatically. Please enter details manually."

    lowered = text.lower()
    has_po_anchor = any(lbl in lowered for lbl in ("po number", "p.o.", "purchase order", "order no"))
    has_total_anchor = ("total" in lowered) or ("amount" in lowered)
    has_digits = bool(re.search(r"\d", text))

    if not (has_po_anchor and has_total_anchor and has_digits):
        return False, "PDF text could not be read automatically. Please enter details manually."

    return True, "Extracted from PDF text layer"


def _extract_header_fields(lines: list[str], full_text: str) -> dict[str, Any]:
    po_number = None
    m_num = _PO_NUM_RE.search(full_text)
    if m_num:
        po_number = m_num.group(1).strip()

    po_date = None
    m_date = _PO_DATE_RE.search(full_text)
    if m_date:
        parsed_d = parse_date(m_date.group(1))
        if parsed_d:
            po_date = parsed_d.isoformat()

    vendor_name = None
    for idx, line in enumerate(lines):
        m_vendor = _VENDOR_INLINE_RE.search(line)
        if m_vendor:
            candidate = m_vendor.group(1).strip(" :-")
            if candidate:
                vendor_name = candidate
                break
        if line.upper() in ("SUPPLIER", "VENDOR") and idx + 1 < len(lines):
            vendor_name = lines[idx + 1].strip()
            break

    total_amount = None
    m_total = _TOTAL_RE.search(full_text)
    if m_total:
        parsed_total = parse_money(m_total.group(1))
        if parsed_total is not None:
            total_amount = f"{parsed_total:.2f}"

    return {
        "po_number": po_number,
        "po_date": po_date,
        "vendor_name": vendor_name,
        "total_amount": total_amount,
    }


def _extract_line_items(lines: list[str]) -> list[dict[str, Any]]:
    start_idx = None
    for idx, line in enumerate(lines):
        if _TABLE_HEADER_RE.search(line):
            start_idx = idx + 1
            break

    if start_idx is None:
        return []

    items: list[dict[str, Any]] = []
    for line in lines[start_idx:]:
        if _TABLE_END_RE.search(line):
            break
        m_row = _LINE_ROW_RE.match(line)
        if m_row:
            qty = parse_money(m_row.group("qty"))
            price = parse_money(m_row.group("price"))
            amount = parse_money(m_row.group("amount"))
            items.append(
                {
                    "sku": m_row.group("sku").strip(),
                    "description": m_row.group("desc").strip(),
                    "quantity": f"{qty:.2f}" if qty is not None else m_row.group("qty").strip(),
                    "unit_price": f"{price:.2f}" if price is not None else m_row.group("price").strip(),
                    "line_total": f"{amount:.2f}" if amount is not None else m_row.group("amount").strip(),
                }
            )
        elif items:
            # Handle wrapped multi-line item descriptions (e.g. second line of MC-027).
            items[-1]["description"] = f"{items[-1]['description']} {line}".strip()

    return items


def extract_po_from_pdf(pdf_bytes: bytes) -> dict[str, Any]:
    """Read digital PDF text layer in memory; return empty fields if scanned or garbled."""
    pages_text: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            txt = page.extract_text() or ""
            if txt.strip():
                pages_text.append(txt)

    full_text = "\n".join(pages_text)
    readable, message = is_text_readable(full_text)
    if not readable:
        # Never prefill garbage when a PDF is scanned or has a corrupted text layer.
        return {
            "readable": False,
            "extraction_method": "manual",
            "message": message,
            "fields": {
                "po_number": None,
                "po_date": None,
                "vendor_name": None,
                "total_amount": None,
            },
            "line_items": [],
        }

    lines = [ln.strip() for ln in full_text.splitlines() if ln.strip()]
    fields = _extract_header_fields(lines, full_text)
    line_items = _extract_line_items(lines)

    return {
        "readable": True,
        "extraction_method": "text_layer",
        "message": message,
        "fields": fields,
        "line_items": line_items,
    }
