"""MongoDB (Atlas) data access.

Every user's data is separate; documents are keyed by the user's id (their Google account id).

Collections
- users          one per Google account (_id = Google "sub"): email, name, picture
- sessions       login sessions (_id = random token in the HttpOnly cookie); auto-expire (TTL index)
- profile        one per user (_id = user id): profile fields + the CV (PDF bytes, filename, text)
- emails         one per send attempt, with user_id (status: sending -> sent | failed)
- oauth_tokens   one per user (_id = user id): Fernet-encrypted Gmail credentials
- oauth_states   pending Gmail connections (state + PKCE verifier + user_id); auto-deleted after 10 min
"""
import logging
from datetime import datetime
from typing import Optional
from urllib.parse import unquote, urlsplit

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database

from .config import settings
from .schemas import PROFILE_FIELDS

log = logging.getLogger(__name__)

# Ids used before login existed (single-user). Claimed by the owner on first login (see auth.py).
LEGACY_PROFILE_ID = "me"
LEGACY_TOKEN_ID = "gmail"
STATE_TTL_SECONDS = 600

_client: Optional[MongoClient] = None  # tests replace this with a mongomock client


def database() -> Database:
    global _client
    if _client is None:
        if not settings.mongodb_uri:
            raise RuntimeError("MONGODB_URI is not set. Add your MongoDB Atlas connection string to .env.")
        _client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=10000, tz_aware=False)
    return _client[database_name()]


def database_name() -> str:
    """Database from the URI path (...mongodb.net/job_outreach?...), else MONGODB_DB."""
    path = urlsplit(settings.mongodb_uri).path.strip("/") if settings.mongodb_uri else ""
    return unquote(path) or settings.mongodb_db


def get_db():
    """FastAPI dependency."""
    yield database()


def init_db() -> None:
    db = database()
    # Duplicate-send protection: one email per (user, idempotency key).
    if "idempotency_key_1" in db.emails.index_information():  # pre-login single-user index
        db.emails.drop_index("idempotency_key_1")
    db.emails.create_index([("user_id", ASCENDING), ("idempotency_key", ASCENDING)], unique=True)
    db.emails.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    db.users.create_index([("email", ASCENDING)])
    db.sessions.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0)  # delete at expiry
    db.oauth_states.create_index([("created_at", ASCENDING)], expireAfterSeconds=STATE_TTL_SECONDS)


def ping() -> bool:
    try:
        database().client.admin.command("ping")
        return True
    except Exception as exc:
        log.warning("MongoDB ping failed: %s", type(exc).__name__)
        return False


# ---- profile helpers ------------------------------------------------------------

def load_profile(db: Database, user_id: str, with_pdf: bool = False) -> dict:
    """The user's profile with every field present ('' when unset). PDF bytes only on request."""
    projection = None if with_pdf else {"resume_pdf": 0}
    doc = db.profile.find_one({"_id": user_id}, projection) or {}
    out = {f: doc.get(f) or "" for f in PROFILE_FIELDS}
    out.update(resume_filename=doc.get("resume_filename") or "", resume_text=doc.get("resume_text") or "")
    if with_pdf:
        out["resume_pdf"] = bytes(doc["resume_pdf"]) if doc.get("resume_pdf") else b""
    return out


def save_profile(db: Database, user_id: str, fields: dict) -> None:
    db.profile.update_one({"_id": user_id}, {"$set": {**fields, "updated_at": datetime.utcnow()}}, upsert=True)
