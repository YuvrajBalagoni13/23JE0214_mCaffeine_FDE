import os
import uuid
from supabase import Client, create_client

BUCKET_NAME = "po-pdfs"
_client: Client | None = None


def _normalize_supabase_url(raw_url: str) -> str:
    # Strip /rest/v1/ if present so supabase-py builds /storage/v1/... against the project root.
    return raw_url.split("/rest/")[0].rstrip("/")


def get_storage_client() -> Client:
    global _client
    if _client is not None:
        return _client
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set")
    _client = create_client(_normalize_supabase_url(url), key)
    return _client


def is_valid_staging_key(key: str | None) -> bool:
    if not key:
        return False
    return key.startswith("staging/") and key.endswith(".pdf") and ".." not in key


def upload_staged_pdf(pdf_bytes: bytes) -> str:
    key = f"staging/{uuid.uuid4().hex}.pdf"
    client = get_storage_client()
    client.storage.from_(BUCKET_NAME).upload(
        path=key,
        file=pdf_bytes,
        file_options={"content-type": "application/pdf"},
    )
    return key


def promote_staged_pdf(staging_key: str, po_id: int) -> str:
    if not is_valid_staging_key(staging_key):
        raise ValueError("Invalid staging PDF key")
    dest_key = f"pos/{po_id}/{uuid.uuid4().hex}.pdf"
    client = get_storage_client()
    client.storage.from_(BUCKET_NAME).move(staging_key, dest_key)
    return dest_key


def create_signed_url(pdf_path: str, expires_in: int = 300) -> str:
    client = get_storage_client()
    res = client.storage.from_(BUCKET_NAME).create_signed_url(pdf_path, expires_in)
    url = res.get("signedURL") or res.get("signedUrl")
    if not url:
        raise RuntimeError("Failed to create signed URL for PDF")
    return url
