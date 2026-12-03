import logging
from pathlib import Path
from urllib.parse import quote

from bson import Binary
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pymongo.database import Database

from ..auth import current_user
from ..config import settings
from ..db import get_db, load_profile, save_profile
from ..schemas import PROFILE_FIELDS, ProfileInput, ProfileOut, ResumeUploadResult
from ..services.ai import AIError, AINotConfigured, extract_resume, resume_to_profile
from ..services.resume import extract_pdf_text, looks_scanned, validate_pdf_bytes

router = APIRouter(prefix="/api/profile", tags=["profile"])
log = logging.getLogger(__name__)


def _out(doc: dict) -> ProfileOut:
    return ProfileOut(**{f: doc[f] for f in PROFILE_FIELDS}, resume_filename=doc["resume_filename"],
                      has_resume_text=bool(doc["resume_text"]))


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


@router.get("", response_model=ProfileOut)
def get_profile(db: Database = Depends(get_db), user: dict = Depends(current_user)):
    return _out(load_profile(db, user["_id"]))


@router.get("/resume")
def view_resume(db: Database = Depends(get_db), user: dict = Depends(current_user)):
    """Returns the current CV inline so the browser's PDF viewer can show it."""
    doc = load_profile(db, user["_id"], with_pdf=True)
    if not doc["resume_pdf"]:
        raise HTTPException(404, "No CV has been uploaded yet.")
    name = doc["resume_filename"] or "resume.pdf"
    return Response(doc["resume_pdf"], media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename=\"{quote(name)}\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.put("", response_model=ProfileOut)
def update_profile(data: ProfileInput, db: Database = Depends(get_db), user: dict = Depends(current_user)):
    fields = {k: (v if k == "professional_summary" else v.strip()) for k, v in data.model_dump().items()}
    save_profile(db, user["_id"], fields)
    return _out(load_profile(db, user["_id"]))


@router.post("/upload-resume", response_model=ResumeUploadResult)
async def upload_resume(file: UploadFile = File(...), db: Database = Depends(get_db), user: dict = Depends(current_user)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Upload a PDF resume only (.pdf).")
    max_bytes = settings.max_resume_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    try:
        validate_pdf_bytes(data, max_bytes)
        text = extract_pdf_text(data)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    # The CV is stored in the database (free hosts wipe local disks); a new upload replaces the old one.
    save_profile(db, user["_id"], {"resume_pdf": Binary(data), "resume_filename": Path(file.filename or "resume.pdf").name[:500],
                      "resume_text": text})
    current = load_profile(db, user["_id"])

    scanned = looks_scanned(text)
    text_source = "gemini_vision" if scanned else "pdf_text"
    applied, suggestions, updates = [], {}, {}
    try:
        extraction = extract_resume(pdf_bytes=data) if scanned else extract_resume(resume_text=text)
        mapped = resume_to_profile(extraction, "" if scanned else text)
        for field, value in mapped.items():
            existing = current.get(field) or ""
            if not existing.strip():
                updates[field] = value  # fill empty fields only
                applied.append(field)
            elif not _same(existing, value):
                suggestions[field] = value  # never overwrite user data silently
        if updates:
            save_profile(db, user["_id"], updates)
        ai_status = "ok"
        if not mapped:
            message = "CV uploaded, but no profile details could be found in it."
        else:
            message = f"CV uploaded. Filled {len(applied)} empty field(s)."
            if suggestions:
                message += f" {len(suggestions)} field(s) differ from your current profile — review them below."
        if scanned:
            message += " (This looked like a scanned PDF, so Gemini read the document image directly.)"
    except AINotConfigured as exc:
        ai_status, message = "not_configured", f"CV saved, but profile auto-fill is unavailable: {exc}"
    except AIError as exc:
        ai_status, message = "failed", f"CV saved, but auto-fill failed: {exc}"
    log.info("Resume uploaded: ai_status=%s source=%s applied=%d suggestions=%d",
             ai_status, text_source, len(applied), len(suggestions))
    return ResumeUploadResult(profile=_out(load_profile(db, user["_id"])), ai_status=ai_status, message=message,
                              text_source=text_source, applied_fields=applied, suggestions=suggestions)
