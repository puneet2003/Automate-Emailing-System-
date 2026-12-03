"""Gmail OAuth 2.0 (web server flow + PKCE) and sending via the Gmail API.

Security notes:
- Tokens never leave the backend. The browser only receives the Google consent URL
  and a connected/not-connected status.
- The full Google credential JSON (incl. refresh token) is Fernet-encrypted with
  TOKEN_ENCRYPTION_KEY before it is written to the database.
"""
import base64
import json
import logging
import os
import secrets
from datetime import datetime, timedelta
from email.message import EmailMessage

from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from pymongo.database import Database

from ..config import settings

log = logging.getLogger(__name__)

# Google may return scopes in a different order or include previously granted ones.
# Without this, oauthlib raises "Scope has changed" during the token exchange.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SCOPES = [GMAIL_SEND_SCOPE, "https://www.googleapis.com/auth/userinfo.email", "openid"]
STATE_TTL = timedelta(minutes=10)


class GmailNotConnected(ValueError):
    pass


def _cipher() -> Fernet:
    if not settings.token_encryption_key:
        raise ValueError("TOKEN_ENCRYPTION_KEY is required before Gmail can be connected. Generate one with Fernet.generate_key().")
    try:
        return Fernet(settings.token_encryption_key.encode())
    except Exception as exc:
        raise ValueError("TOKEN_ENCRYPTION_KEY must be a valid Fernet key.") from exc


def encrypt_token(data: str) -> str:
    return _cipher().encrypt(data.encode()).decode()


def decrypt_token(data: str) -> str:
    try:
        return _cipher().decrypt(data.encode()).decode()
    except InvalidToken as exc:
        raise GmailNotConnected("Stored Gmail token cannot be decrypted (TOKEN_ENCRYPTION_KEY changed?). Reconnect Gmail.") from exc


def _client_config() -> dict:
    if not settings.google_client_id or not settings.google_client_secret:
        raise ValueError("Google OAuth is not configured. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env.")
    return {"web": {"client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [settings.google_redirect_uri]}}


def _flow(pkce: bool = False) -> Flow:
    return Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=settings.google_redirect_uri,
                                   autogenerate_code_verifier=pkce)


def authorization_url(db: Database, user_id: str) -> str:
    _cipher()  # fail early (before the user consents) if the encryption key is missing/invalid
    flow = _flow(pkce=True)  # PKCE: protects the authorization code in transit
    state = secrets.token_urlsafe(32)
    url, _ = flow.authorization_url(
        access_type="offline",  # ask for a refresh token
        prompt="consent",       # make Google return a refresh token even on re-connect
        state=state,
    )
    # The callback runs in a new request with a new Flow object (and possibly after a
    # --reload restart), so the state and PKCE code_verifier are persisted in the DB.
    # (A TTL index also deletes abandoned states automatically.)
    db.oauth_states.delete_many({"created_at": {"$lt": datetime.utcnow() - STATE_TTL}})
    db.oauth_states.insert_one({"_id": state, "user_id": user_id, "code_verifier": flow.code_verifier or "",
                                "created_at": datetime.utcnow()})
    return url


def complete_callback(code: str, state: str, db: Database) -> str:
    # find_one_and_delete: the state can be used exactly once, even with concurrent requests.
    pending = db.oauth_states.find_one_and_delete({"_id": state}) if state else None
    if not pending or not pending.get("user_id"):
        raise ValueError("Invalid or expired OAuth state. Start the Gmail connection again.")
    if pending["created_at"] < datetime.utcnow() - STATE_TTL:
        raise ValueError("The Gmail connection request expired. Start the Gmail connection again.")

    flow = _flow()
    flow.code_verifier = pending.get("code_verifier") or None
    try:
        flow.fetch_token(code=code)
    except Exception as exc:
        log.warning("Google token exchange failed: %s", type(exc).__name__)
        text = str(exc)
        if "invalid_client" in text:
            raise ValueError("Google rejected the OAuth client (check GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET).") from exc
        if "redirect_uri_mismatch" in text:
            raise ValueError("Redirect URI mismatch. Add GOOGLE_REDIRECT_URI exactly to the OAuth client in Google Cloud.") from exc
        raise ValueError("Google did not accept the authorization code. Please try connecting again.") from exc

    creds = flow.credentials
    granted = set(creds.granted_scopes or creds.scopes or [])
    if granted and GMAIL_SEND_SCOPE not in granted:
        raise ValueError("Gmail send permission was not granted. Reconnect and tick the 'Send email on your behalf' box.")
    if not creds.refresh_token:
        raise ValueError("Google did not return a refresh token. Remove the app at myaccount.google.com/permissions and reconnect.")

    service = build("oauth2", "v2", credentials=creds, cache_discovery=False)
    email = service.userinfo().get().execute().get("email", "")

    # The state remembers which signed-in user started the connection.
    db.oauth_tokens.update_one({"_id": pending["user_id"]}, {"$set": {
        "email": email, "encrypted_token": encrypt_token(creds.to_json()), "connected": True,
        "updated_at": datetime.utcnow()}}, upsert=True)
    log.info("Gmail connected (token stored encrypted).")
    return email


def credentials(db: Database, user_id: str) -> Credentials:
    row = db.oauth_tokens.find_one({"_id": user_id}) or {}
    if not row.get("connected") or not row.get("encrypted_token"):
        raise GmailNotConnected("Connect Gmail before sending an email.")
    info = json.loads(decrypt_token(row["encrypted_token"]))
    creds = Credentials.from_authorized_user_info(info, SCOPES)
    if not creds.valid:
        if not creds.refresh_token:
            raise GmailNotConnected("Gmail authorization expired. Disconnect and reconnect Gmail.")
        try:
            creds.refresh(Request())
        except RefreshError as exc:
            raise GmailNotConnected("Google revoked or expired the Gmail authorization. Disconnect and reconnect Gmail.") from exc
        db.oauth_tokens.update_one({"_id": user_id}, {"$set": {
            "encrypted_token": encrypt_token(creds.to_json()), "updated_at": datetime.utcnow()}})
    return creds


def token_status(db: Database, user_id: str) -> dict:
    """Connection status for the UI. Verifies the stored token can be decrypted."""
    row = db.oauth_tokens.find_one({"_id": user_id}) or {}
    email = row.get("email", "")
    if not row.get("connected") or not row.get("encrypted_token"):
        return {"connected": False, "email": "", "error": ""}
    try:
        info = json.loads(decrypt_token(row["encrypted_token"]))
    except (GmailNotConnected, ValueError) as exc:
        return {"connected": False, "email": email, "error": str(exc)}
    if not info.get("refresh_token"):
        return {"connected": False, "email": email, "error": "Stored Gmail token has no refresh token. Reconnect Gmail."}
    return {"connected": True, "email": email, "error": ""}


def revoke(db: Database, user_id: str) -> None:
    """Best-effort revoke at Google, then delete the local token."""
    row = db.oauth_tokens.find_one({"_id": user_id})
    if not row:
        return
    if row.get("encrypted_token"):
        try:
            import requests
            info = json.loads(decrypt_token(row["encrypted_token"]))
            token = info.get("refresh_token") or info.get("token")
            if token:
                requests.post("https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=10)
        except Exception as exc:  # revocation failure must not block local disconnect
            log.warning("Google token revoke failed: %s", type(exc).__name__)
    db.oauth_tokens.update_one({"_id": user_id}, {"$set": {
        "connected": False, "email": "", "encrypted_token": "", "updated_at": datetime.utcnow()}})


def build_message(recipient: str, subject: str, body: str, resume_pdf: bytes, resume_filename: str, attach: bool) -> EmailMessage:
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    if attach and resume_pdf:
        message.add_attachment(resume_pdf, maintype="application", subtype="pdf",
                               filename=resume_filename or "resume.pdf")
    return message


def send(db: Database, user_id: str, recipient: str, subject: str, body: str, resume_pdf: bytes, resume_filename: str, attach: bool) -> str:
    message = build_message(recipient, subject, body, resume_pdf, resume_filename, attach)
    service = build("gmail", "v1", credentials=credentials(db, user_id), cache_discovery=False)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    result = service.users().messages().send(userId="me", body={"raw": raw}).execute()
    return result["id"]
