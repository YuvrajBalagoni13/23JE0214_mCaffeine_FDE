import base64
import hashlib
import hmac
import json
import os
import time
import bcrypt
from fastapi import HTTPException, Request

from db import get_conn

COOKIE_NAME = "session"
SESSION_TTL_SECONDS = 8 * 3600  # 8-hour short-lived session


def _get_secret() -> bytes:
    secret = os.environ.get("SESSION_SECRET")
    if not secret:
        raise RuntimeError("SESSION_SECRET environment variable is not set")
    return secret.encode("utf-8")


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def verify_password(plain_password: str, password_hash: str) -> bool:
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except ValueError:
        return False


# Token design: base64url(JSON {"uid": int, "exp": unix_ts}) + "." + base64url(HMAC-SHA256).
# Signed with SESSION_SECRET so no server-side session table is required on serverless Vercel.
# Signature is checked with hmac.compare_digest (constant-time) before enforcing exp > now().
# Expiry is kept short (8h) to limit token replay window without needing a token blocklist.
# get_current_user still queries PostgreSQL on every request so role changes apply immediately.
def create_token(user_id: int, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    payload = {"uid": user_id, "exp": int(time.time()) + ttl_seconds}
    payload_b64 = _b64_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(_get_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64_encode(sig)}"


def verify_token(token: str) -> int | None:
    if not token or "." not in token:
        return None
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            _get_secret(), payload_b64.encode("ascii"), hashlib.sha256
        ).digest()
        provided_sig = _b64_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
        uid = payload.get("uid")
        exp = payload.get("exp")
        if not isinstance(uid, int) or not isinstance(exp, (int, float)):
            return None
        if exp <= time.time():
            return None
        return uid
    except Exception:
        return None


def _extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get(COOKIE_NAME)
    if cookie_token:
        return cookie_token
    return None


def get_current_user(request: Request) -> dict:
    token = _extract_token(request)
    user_id = verify_token(token) if token else None
    if user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    with get_conn() as conn:
        user = conn.execute(
            """
            SELECT id, username, full_name, is_creator, is_approver
            FROM users
            WHERE id = %s
            """,
            (user_id,),
        ).fetchone()

    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user
