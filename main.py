import logging
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from db import get_conn
from routes.auth_routes import router as auth_router
from routes.po_routes import router as po_router

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("po-app")

app = FastAPI(title="Purchase Order Tracker")


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code >= 500:
        log.error("HTTP %s on %s %s: %s", exc.status_code, request.method, request.url.path, exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": str(exc.detail)},
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    field_errors = {}
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", []) if part != "body")
        field_errors[loc or "request"] = err.get("msg", "Invalid value")
    log.warning("Validation error on %s %s: %s", request.method, request.url.path, list(field_errors.keys()))
    return JSONResponse(
        status_code=422,
        content={
            "error": "Invalid request data",
            "field_errors": field_errors,
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # Log type and message without request bodies/headers so secrets and PDF bytes never leak.
    log.error("Unhandled %s on %s %s: %s", type(exc).__name__, request.method, request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error"},
    )


@app.get("/health")
def health():
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "db": "up"}
    except Exception as exc:
        log.error("Health check failed: %s", exc)
        return JSONResponse({"status": "error", "db": "down"}, status_code=503)


app.include_router(auth_router)
app.include_router(po_router)

# Serve public/ locally; on Vercel, CDN serves public/ directly with zero-config.
if Path("public").is_dir():
    app.mount("/", StaticFiles(directory="public", html=True), name="static")
