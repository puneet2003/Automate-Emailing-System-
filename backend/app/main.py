import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .config import settings
from .db import init_db, ping
from . import auth
from .routers import emails, gmail, jobs, profile

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

init_db()  # creates MongoDB indexes (idempotent; never deletes data)

missing = [k for k, ok in (("MONGODB_URI", settings.mongodb_uri), ("GEMINI_API_KEY", settings.gemini_api_key),
                           ("GOOGLE_CLIENT_ID", settings.google_client_id),
                           ("GOOGLE_CLIENT_SECRET", settings.google_client_secret),
                           ("TOKEN_ENCRYPTION_KEY", settings.token_encryption_key)) if not ok]
if missing:
    log.warning("Missing settings in .env: %s", ", ".join(missing))  # names only, never values

app = FastAPI(title="AI Job Outreach Assistant", version="1.1.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.frontend_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
for r in (auth.router, profile.router, jobs.router, emails.router, gmail.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    db_ok = ping()
    return {"status": "ok" if db_ok else "degraded", "database": "ok" if db_ok else "unreachable",
            "config": settings.config_status()}
