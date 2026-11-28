import io
import logging
import os
import re
from typing import Any
import httpx
import pdfplumber

from checks import parse_date, parse_money

log = logging.getLogger("po-app")

MAX_OCR_PAGES = 3
MAX_OCR_IMAGE_BYTES = 950_000  # Keep JPEG payload safely under OCR.space 1 MB free-tier cap.
OCR_TIMEOUT_SECONDS = 20.0
OCR_SPACE_URL = "https://api.ocr.space/parse/image"

# Characters expected in normal English/Indian PO text layers.
_ALLOWED_NON_ALNUM = set(".,:/-#()|₹&+%*'\"_[] \t\r\n")

_PO_NUM_RE = re.compile(
    r"(?:Purchase\s+Order\s+No\.?|PO\s*Number|P\.?\s*O\.?\s*#|Order\s+No\.?)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-_/]*\d[A-Za-z0-9\-_/]*)",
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
    r"(?:PO\s+TOTAL|Grand\s+Total|Total\s+Amount)\s*[:\-\t ]+((?:₹|Rs\.?|INR)?\s*[\d,]+(?:\.\d{1,2})?)",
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


def _split_columns(line: str) -> list[str]:
    if "\t" in line:
        return [c.strip() for c in line.split("\t") if c.strip()]
    return [c.strip() for c in re.split(r"\s{2,}", line) if c.strip()]


def _extract_header_fields(lines: list[str], full_text: str) -> dict[str, Any]:
    po_number = None
    po_date = None
    vendor_name = None

    # Handle boxed layouts where labels are on one line and values are directly below them.
    for idx, line in enumerate(lines[:-1]):
        cols = _split_columns(line)
        next_cols = _split_columns(lines[idx + 1])

        if len(cols) >= 2 and len(next_cols) >= 2:
            for col_idx, col_label in enumerate(cols):
                if col_idx >= len(next_cols):
                    continue
                low = col_label.lower()
                val = next_cols[col_idx]
                if not po_number and any(k in low for k in ("purchase order no", "po number", "order no")):
                    if any(ch.isdigit() for ch in val):
                        po_number = val
                if not po_date and any(k in low for k in ("order date", "po date")):
                    parsed_d = parse_date(val)
                    if parsed_d:
                        po_date = parsed_d.isoformat()

        if not vendor_name and cols and cols[0].upper() in ("SUPPLIER", "VENDOR") and next_cols:
            vendor_name = next_cols[0]

    if not po_number:
        m_num = _PO_NUM_RE.search(full_text)
        if m_num:
            po_number = m_num.group(1).strip()

    if not po_date:
        m_date = _PO_DATE_RE.search(full_text)
        if m_date:
            parsed_d = parse_date(m_date.group(1))
            if parsed_d:
                po_date = parsed_d.isoformat()

    if not vendor_name:
        for idx, line in enumerate(lines):
            m_vendor = _VENDOR_INLINE_RE.search(line)
            if m_vendor:
                candidate = m_vendor.group(1).strip(" :-")
                if candidate:
                    vendor_name = candidate
                    break
            if line.upper() in ("SUPPLIER", "VENDOR") and idx + 1 < len(lines):
                vendor_name = _split_columns(lines[idx + 1])[0]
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
    for raw_line in lines[start_idx:]:
        # Collapse OCR table tabs into spaces so one regex handles both text-layer and OCR tables.
        line = " ".join(raw_line.split())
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


def _render_page_to_jpeg(page, max_bytes: int = MAX_OCR_IMAGE_BYTES) -> bytes:
    """Render a PDF page to an RGB JPEG compressed strictly under max_bytes."""
    img = page.to_image(resolution=200).original.convert("RGB")
    for quality in (85, 70, 55):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data

    # Downscale iteratively if a dense scan still exceeds max_bytes at lower JPEG quality.
    while True:
        new_w = max(1, int(img.width * 0.75))
        new_h = max(1, int(img.height * 0.75))
        if new_w == img.width and new_h == img.height:
            return data
        img = img.resize((new_w, new_h))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=65, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data


def _ocr_pdf_pages(pdf) -> str:
    """Send up to MAX_OCR_PAGES compressed JPEG pages to OCR.space and return combined text."""
    api_key = os.environ.get("OCR_SPACE_API_KEY", "").strip()
    if not api_key:
        return ""

    page_texts: list[str] = []
    for idx, page in enumerate(pdf.pages[:MAX_OCR_PAGES]):
        jpg_bytes = _render_page_to_jpeg(page)
        resp = httpx.post(
            OCR_SPACE_URL,
            headers={"apikey": api_key},
            files={"file": (f"page_{idx + 1}.jpg", jpg_bytes, "image/jpeg")},
            data={"language": "eng", "OCREngine": "2", "isTable": "true"},
            timeout=OCR_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("IsErroredOnProcessing"):
            raise RuntimeError(str(payload.get("ErrorMessage") or "OCR processing failed"))
        for parsed in payload.get("ParsedResults") or []:
            txt = parsed.get("ParsedText") or ""
            if txt.strip():
                page_texts.append(txt)

    return "\n".join(page_texts)


def _build_manual_fallback(message: str) -> dict[str, Any]:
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


def extract_po_from_pdf(pdf_bytes: bytes) -> dict[str, Any]:
    """Read digital PDF text layer first; fall back to OCR.space only if unreadable."""
    pages_text: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            txt = page.extract_text() or ""
            if txt.strip():
                pages_text.append(txt)

        full_text = "\n".join(pages_text)
        readable, message = is_text_readable(full_text)
        extraction_method = "text_layer"

        if not readable:
            try:
                ocr_text = _ocr_pdf_pages(pdf)
            except Exception as exc:
                log.warning("OCR fallback failed: %s", type(exc).__name__)
                ocr_text = ""

            ocr_readable, _ = is_text_readable(ocr_text)
            if not ocr_readable:
                return _build_manual_fallback(message)

            full_text = ocr_text
            extraction_method = "ocr"
            message = "Read with OCR : review & verify every field"

    lines = [ln.strip() for ln in full_text.splitlines() if ln.strip()]
    fields = _extract_header_fields(lines, full_text)
    line_items = _extract_line_items(lines)

    return {
        "readable": True,
        "extraction_method": extraction_method,
        "message": message,
        "fields": fields,
        "line_items": line_items,
    }
