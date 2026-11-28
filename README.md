# PO Tracker: 23JE0214 - Yuvraj Ganesh Balagoni
**Live URL** - https://23-je-0214-m-caffeine-fde.vercel.app \
**github repo** - https://github.com/YuvrajBalagoni13/23JE0214_mCaffeine_FDE \
**AI Transcript** - https://drive.google.com/drive/folders/1mSJZ1bo9YnsFEfyeRqof8KyYQUfjnqTx?usp=sharing 

So the assignment was to build an internal tool that replaces the inbox & spreadsheet PO (purchase orders) workflow. Where creator uploads a PO pdf. the server reads it & checks the numbers & tells if it is duplicate or not and an approver (never the creator) approves or rejects the submitted PO by a creator.

## Test Logins
password for all 4 users is - 'Test@12345' \
usernames - creator1, creator2, approver1, lead1 with their respective roles as mentioned in the assignment document.

## 2. Implemented Scope (Core A, Core B, Part 1 & Optional OCR)

- **Core A:** bcrypt login, HMAC-SHA256 signed stateless tokens, server-enforced roles and ownership, strict state machine (DRAFT -> SUBMITTED -> APPROVED / REJECTED -> SUBMITTED [RESUBMIT]), atomic approve/reject, and DB-enforced append-only po_history via the BEFORE UPDATE OR DELETE trigger in [schema.sql](schema.sql).
- **Core B:** Hosted on Vercel + Supabase PostgreSQL, private Supabase Storage bucket po-pdfs with 60-second signed URLs generated per click, GET /health DB check, global JSON error handlers ({"error": "..."}), stdout logging without secrets or PDF contents, and environment variable config ([.env.example](.env.example)).
- **Part 1 — Level 1 & Level 2:** Digital PDF upload (4 MB max, PDF-only magic-byte check), in-memory pdfplumber text extraction for header fields (PO number, PO date, vendor name, total amount) and line items (SKU, description, quantity, unit price, line total, including wrapped multi-line descriptions), pure server-side validation in [checks.py](checks.py), editable review form/table with failed-field highlighting, and 409 duplicate PO blocking before storage.
- **Optional OCR Challenge (sample_4_garbled.pdf):** Automatic fallback to OCR.space API when the text layer is empty or garbled. Handles boxed header grids (Purchase Order No., Order Date, SUPPLIER), Sr. columns, Rs. amounts, and Grand Total. Sets extraction_method to ocr and displays "Read with OCR : review & verify every field" in the UI.

### Sample Data Verification (samples/)

| File | Tested Behaviour |
|---|---|
| samples/sample_1_digital.pdf | text_layer: extracts PO-2026-001, 15-11-2026 -> 2026-11-15, ABC Industries, 5 line items (including wrapped MC-027), totals match ₹2,54,200.00. |
| samples/sample_2_mismatch.pdf | text_layer: extracts PO-2026-003 (INR), line items sum to ₹1,24,500.00 vs printed ₹1,42,500.00; PO math check fails and blocks submit until fixed. |
| samples/sample_3_resent.pdf | text_layer: extracts PO-2026-001 (15 Nov 2026); rejected with 409 PO number already exists if PO-2026-001 is already saved, without storing the duplicate file. |
| samples/sample_4_garbled.pdf | Garbled text layer is rejected by is_text_readable; OCR.space fallback reads PO-2026-005 (22/11/2026, Green Leaf Naturals, 4 items, Rs. 1,91,400.00) as ocr (or falls back to manual if OCR is unavailable). |

---

## 3. How to Run Locally

1. **Create and activate virtual environment & install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements-dev.txt
   ```
2. **Configure environment variables:** Copy .env.example to .env and fill in DATABASE_URL (Supabase transaction pooler), SUPABASE_URL, SUPABASE_SERVICE_KEY, SESSION_SECRET, and OCR_SPACE_API_KEY (optional, for OCR fallback).
3. **Apply schema and seed test users (already applied on hosted Supabase):**
   ```bash
   psql "$DATABASE_URL" -f schema.sql
   python seed.py
   ```
4. **Run automated tests:**
   ```bash
   pytest -v
   ```
   19 unit tests across tests/test_checks.py, tests/test_extraction.py, and tests/test_permissions.py.
5. **Start the server:**
   ```bash
   uvicorn main:app --reload
   ```
   Open http://localhost:8000 in your browser, or run ./scripts/smoke_test.sh http://127.0.0.1:8000 for API smoke tests.

---

## 4. Architecture & Upload Request Journey

### System Architecture

![System Architecture](imgs/architecture.jpeg)

### PDF Upload Flow Diagram

![PDF Upload Flow](imgs/pdf-flow.jpeg)

### Request Journey: Clicking "Upload & Read PDF" (browser -> backend -> storage -> database -> response)

1. **Browser ([public/app.js](public/app.js), handleExtractPdf):** Sends the selected file as multipart form data to POST /api/pos/extract with session credentials.
2. **Authentication & Role Check ([auth.py](auth.py), [permissions.py](permissions.py)):** get_current_user verifies the HMAC-SHA256 token and reloads the user and roles from PostgreSQL (401 if invalid or expired); require_creator enforces the creator role (403 otherwise).
3. **File Validation ([routes/po_routes.py](routes/po_routes.py), extract_po):** Checks PDF filename/content type, reads at most 4 MB + 1 byte (413 if over Vercel-safe 4 MB limit), and verifies %PDF- magic bytes (422 if invalid).
4. **Text Extraction & OCR Fallback ([extraction.py](extraction.py), extract_po_from_pdf):** Opens bytes in memory with pdfplumber and runs is_text_readable. If readable, parses header and line items as text_layer. If unreadable or garbled, renders up to 3 pages as JPEGs under 1 MB, sends them to OCR.space (20s timeout), re-checks readability, and parses through the same parser (ocr), or falls back to empty fields (manual).
5. **Database Duplicate Check ([routes/po_routes.py](routes/po_routes.py)):** If a PO number was extracted, queries purchase_orders in PostgreSQL (SELECT 1 FROM purchase_orders WHERE po_number = %s). If it already exists, returns 409 immediately without uploading the file to storage.
6. **Storage Staging ([storage.py](storage.py), upload_staged_pdf):** Uploads the in-memory PDF bytes to the private po-pdfs bucket under staging/&lt;uuid&gt;.pdf. Later, when the creator saves the draft or submits (POST /api/pos or PUT /api/pos/{id}), promote_staged_pdf moves the file to pos/&lt;po_id&gt;/&lt;uuid&gt;.pdf and stores pdf_path along with purchase_orders and po_line_items in one database transaction.
7. **Server Validation & Response ([checks.py](checks.py), validate_po):** Validates required fields, positive numbers, line math (within ₹1), and PO total vs sum of lines (within ₹1; "Line items not checked" if empty), returning {pdf_key, readable, extraction_method, message, fields, line_items, checks} so the UI highlights any failed fields.

---

## 5. Readable vs Unreadable PDFs & OCR Fallback

- **Readability check ([extraction.py](extraction.py), is_text_readable):** Character length alone is misleading because corrupted font-encoding layers like sample_4_garbled.pdf still yield hundreds of characters. A text layer is accepted only when it has at least 20 non-whitespace characters, an ASCII alphanumeric ratio of at least 0.55, a junk-symbol ratio of at most 0.08, and domain anchors (a PO label such as PO Number / P.O. / Purchase Order / Order No, a total/amount keyword, and digits).
- **How OCR works (_ocr_pdf_pages, _render_page_to_jpeg):** When is_text_readable fails, up to 3 pages are rendered at 200 DPI, converted to RGB JPEG, and compressed iteratively (quality 85 -> 70 -> 55, plus downscaling if needed) to stay under 950 KB before calling OCR.space (20s timeout). Returned text must pass is_text_readable and runs through the exact same parser and validate_po checks.
- **Where OCR can fail:** Blurry or skewed phone photos, handwritten documents, POs longer than 3 pages, OCR.space API downtime or rate limits, or character misreads (such as 8 vs B or skipped Sr. numbers). Whenever ocr is used, the UI warns the creator ("Read with OCR : review & verify every field"), and server-side math checks catch arithmetic errors before submit.

---

## 6. Authorization Choices (401 / 403 / 404 / 409) & Code Locations

| Status | Rule | Rationale | Where Enforced |
|---|---|---|---|
| 401 | Missing, tampered, expired token, or unknown user | Client must authenticate | [auth.py](auth.py) (get_current_user) |
| 403 | Non-creator calls extract/create/edit/submit; non-approver calls queue/approve/reject | Caller is authenticated but lacks the required role | [permissions.py](permissions.py) (require_creator, require_approver) |
| 403 | Creator tries to approve or reject their own PO (including lead1) | Self-approval control gap forbidden even for dual-role users | [permissions.py](permissions.py) (ensure_can_decide) |
| 404 | Creator accesses another creator's PO; approver accesses any DRAFT not owned by them; unknown PO ID | Returning 404 instead of 403 avoids leaking whether a PO ID or unsubmitted draft exists | [permissions.py](permissions.py) (ensure_can_view, ensure_can_edit, ensure_can_submit, ensure_can_decide) |
| 409 | Editing/submitting SUBMITTED or APPROVED PO; deciding non-SUBMITTED PO; second approve; duplicate PO number | Conflicting state transition or DB UNIQUE(po_number) violation | [permissions.py](permissions.py), [routes/po_routes.py](routes/po_routes.py) |
| 422 | Empty PO number, blank reject reason, non-PDF file, failed submit checks | Invalid payload or business validation failure | [routes/po_routes.py](routes/po_routes.py), [checks.py](checks.py) (validate_po) |

Every protected route in [routes/po_routes.py](routes/po_routes.py) depends on get_current_user and invokes the corresponding guard in [permissions.py](permissions.py) before reading or mutating data, including GET /api/pos/{id}/pdf-url and GET /api/pos/{id}/history.

---

## 7. Key Decisions, Libraries & Starter Code

- **No starter template used** 
- **Libraries:** FastAPI, psycopg 3, supabase-py (service-role client for private bucket po-pdfs), bcrypt, pdfplumber, httpx (OCR.space client), python-multipart, python-dotenv, and pytest.
- **Stateless HMAC-SHA256 sessions ([auth.py](auth.py)):** Avoids a sessions table on serverless Vercel while re-querying users on every request so role changes apply immediately.
- **Decimal math everywhere ([checks.py](checks.py), [routes/po_routes.py](routes/po_routes.py)):** Avoids floating-point rounding bugs on currency values stored as NUMERIC(14,2).
- **Zero-build vanilla UI (public/):** Plain HTML/CSS/JS served by Vercel CDN in production and StaticFiles locally, keeping deployments fast and simple.
- **Clearing rejection_reason on resubmit ([routes/po_routes.py](routes/po_routes.py)):** Resubmitting clears purchase_orders.rejection_reason, while the original REJECT row and reason remain permanently in po_history.

---

## 8. Known Limitations & What I Would Do Next

- **Limitations:**
  - **Template-coupled line parser:** [extraction.py](extraction.py) handles the two PEP Brands layouts (inline SKU/Description/Qty/Unit Price/Amount and boxed Sr./Item Code/... tables) plus wrapped descriptions, rather than arbitrary third-party vendor templates.
  - **Orphaned staging PDFs:** If a creator uploads a PDF (staging/&lt;uuid&gt;.pdf) and closes the browser without saving a draft, that staged object stays in po-pdfs/staging/.
  - **OCR page cap & latency:** OCR processes up to 3 pages sequentially against OCR.space (20s per-page timeout), which can approach serverless function timeouts on slow networks.
  - **Supabase free-tier pausing:** Inactive free-tier Supabase projects pause after roughly a week and must be resumed from the Supabase dashboard.
- **Next Steps:**
  1. Add a scheduled cleanup job or storage lifecycle rule to delete staging/ objects older than 24 hours.
  3. Add strict Origin header validation / CSRF protection for cookie-authenticated state-changing requests.
  4. Self-hosted OCR microservice: Replace the third-party OCR.space API with a lightweight Dockerized OCR service (such as Tesseract with image preprocessing or RapidOCR for boxed tables) deployed separately from Vercel and called by the backend over HTTP with a timeout and internal auth header. This keeps supplier PO documents within our own infrastructure, removes the 1 MB image/rate limits, and avoids bundling native binaries into Vercel  serverless functions.
