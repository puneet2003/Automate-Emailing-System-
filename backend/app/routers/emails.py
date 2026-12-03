import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from googleapiclient.errors import HttpError
from pymongo import DESCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from ..auth import current_user
from ..db import get_db, load_profile
from ..schemas import HistoryOut, SendRequest
from ..services import gmail

router = APIRouter(prefix="/api/emails", tags=["emails"])
log = logging.getLogger(__name__)


def _out(doc: dict) -> HistoryOut:
    return HistoryOut(id=str(doc["_id"]), **{k: doc.get(k, "") for k in (
        "recipient", "company", "job_title", "subject", "body", "status", "gmail_message_id", "error_message")},
        created_at=doc["created_at"])


@router.get("/history", response_model=list[HistoryOut])
def history(db: Database = Depends(get_db), user: dict = Depends(current_user)):
    return [_out(d) for d in db.emails.find({"user_id": user["_id"]}).sort("created_at", DESCENDING).limit(500)]


def _reserve(db: Database, user_id: str, data: SendRequest) -> dict:
    """Claim the idempotency key before calling Gmail so the same draft cannot be sent twice,
    even with a double click or two tabs (unique index on idempotency_key)."""
    fields = dict(recipient=str(data.recipient), company=data.company, job_title=data.job_title,
                  subject=data.subject, body=data.body, status="sending", error_message="", gmail_message_id="")
    try:
        db.emails.insert_one({"user_id": user_id, "idempotency_key": data.idempotency_key, "created_at": datetime.utcnow(), **fields})
    except DuplicateKeyError:
        # Only a failed attempt may be retried with the same key (atomic status check).
        retried = db.emails.find_one_and_update({"user_id": user_id, "idempotency_key": data.idempotency_key, "status": "failed"},
                                                {"$set": fields}, return_document=True)
        if retried:
            return retried
    return db.emails.find_one({"user_id": user_id, "idempotency_key": data.idempotency_key})


@router.post("/send", response_model=HistoryOut)
def send_email(data: SendRequest, db: Database = Depends(get_db), user: dict = Depends(current_user)):
    """Sends ONE email. Only called when the user clicks Send and confirms."""
    existing = db.emails.find_one({"user_id": user["_id"], "idempotency_key": data.idempotency_key})
    if existing and existing["status"] == "sent":
        return _out(existing)  # duplicate submit: return the original result, do not resend
    if existing and existing["status"] == "sending":
        raise HTTPException(409, "This email is already being sent. Check Email History before retrying.")

    try:
        gmail.credentials(db, user["_id"])  # fail fast (and without a history entry) if Gmail is not connected
    except (gmail.GmailNotConnected, ValueError) as exc:
        raise HTTPException(409, str(exc))

    item = _reserve(db, user["_id"], data)
    if not item:
        raise HTTPException(409, "This email could not be reserved for sending. Please try again.")
    if item["status"] != "sending":
        return _out(item)
    profile = load_profile(db, user["_id"], with_pdf=True)
    try:
        message_id = gmail.send(db, user["_id"], str(data.recipient), data.subject, data.body,
                                profile["resume_pdf"], profile["resume_filename"], data.attach_resume)
    except Exception as exc:
        if isinstance(exc, HttpError):
            reason = f"Gmail API error {exc.resp.status}: {exc.reason or 'request rejected'}"
        elif isinstance(exc, (gmail.GmailNotConnected, ValueError)):
            reason = str(exc)
        else:
            reason = f"Gmail request failed ({type(exc).__name__})."
        log.warning("Email send failed: %s", reason)
        db.emails.update_one({"_id": item["_id"]}, {"$set": {"status": "failed", "error_message": reason}})
        raise HTTPException(502, f"Email was not sent. {reason}")
    item = db.emails.find_one_and_update({"_id": item["_id"]},
                                         {"$set": {"status": "sent", "gmail_message_id": message_id}},
                                         return_document=True)
    log.info("Email sent via Gmail (history id=%s)", item["_id"])
    return _out(item)
