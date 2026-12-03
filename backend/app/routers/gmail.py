import logging
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pymongo.database import Database

from ..config import settings
from ..auth import current_user
from ..db import get_db
from ..services import gmail

router = APIRouter(prefix="/api/gmail", tags=["gmail"])
log = logging.getLogger(__name__)


def _back_to_frontend(**params: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.frontend_url.rstrip('/')}/?{urlencode(params)}")


@router.get("/status")
def status(db: Database = Depends(get_db), user: dict = Depends(current_user)):
    return gmail.token_status(db, user["_id"])


@router.get("/auth")
def auth(db: Database = Depends(get_db), user: dict = Depends(current_user)):
    """Returns the Google consent URL. The browser navigates there."""
    try:
        return {"authorization_url": gmail.authorization_url(db, user["_id"])}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/callback")
def callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None,
             db: Database = Depends(get_db)):
    """Google redirects here after consent (must match GOOGLE_REDIRECT_URI exactly)."""
    if error:  # e.g. access_denied when the user clicks Cancel
        msg = "Gmail access was not granted." if error == "access_denied" else f"Google returned an error: {error}"
        return _back_to_frontend(gmail="error", message=msg)
    if not code or not state:
        return _back_to_frontend(gmail="error", message="Missing authorization code. Start the Gmail connection again.")
    try:
        gmail.complete_callback(code, state, db)
        return _back_to_frontend(gmail="connected")
    except ValueError as exc:
        return _back_to_frontend(gmail="error", message=str(exc))
    except Exception as exc:
        log.exception("Unexpected Gmail callback failure")
        return _back_to_frontend(gmail="error", message=f"Gmail connection failed ({type(exc).__name__}).")


@router.post("/disconnect")
def disconnect(db: Database = Depends(get_db), user: dict = Depends(current_user)):
    gmail.revoke(db, user["_id"])
    return {"connected": False, "email": "", "error": ""}
