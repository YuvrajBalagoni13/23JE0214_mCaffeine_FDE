import os, logging
import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import JSONResponse

load_dotenv()
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("po-app")
app = FastAPI()

def check_db():
    with psycopg.connect(os.environ["DATABASE_URL"],
                         connect_timeout=5,
                         prepare_threshold=None) as conn:  # needed for pooler
        conn.execute("SELECT 1")

@app.get("/")
def root():
    return {"message": "PO tool is running"}

@app.get("/health")
def health():
    try:
        check_db()
        return {"status": "ok", "db": "up"}
    except Exception as e:
        log.error("health check failed: %s", e)
        return JSONResponse({"status": "error", "db": "down"}, status_code=503)
