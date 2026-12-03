from fastapi import APIRouter, Depends, HTTPException
from pymongo.database import Database

from ..auth import current_user
from ..db import get_db, load_profile
from ..schemas import (PROFILE_FIELDS, AnalyzeRequest, GeneratedEmail, GenerateRequest, JobDetails, ProfileInput,
                       ReferralRequest, RefinedEmail, RefineRequest)
from ..services.ai import AIError, AINotConfigured, analyze_post, generate_email, generate_referral, refine_email
from ..services.jobpage import JobPageError, fetch_job_page

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _profile(db: Database, user: dict) -> ProfileInput:
    doc = load_profile(db, user["_id"])
    return ProfileInput(**{f: doc[f] for f in PROFILE_FIELDS})


@router.post("/analyze", response_model=JobDetails)
def analyze(data: AnalyzeRequest, user: dict = Depends(current_user)):
    """Accepts pasted job text, a job link, or both. Pasted text is used as-is; a link is fetched."""
    text, url, hint = data.post_text, "", ""
    if data.url:
        try:
            page = fetch_job_page(data.url)
        except JobPageError as exc:
            if len(text) < 20:  # nothing else to work with
                raise HTTPException(422, str(exc))
            page = None
        if page:
            url, hint = page["url"], page["job_id_hint"]
            text = (text + "\n\n--- Job page content ---\n" + page["text"]) if text else page["text"]
        else:
            url = data.url
    try:
        return analyze_post(text[:40000], url, hint)
    except AINotConfigured as exc:
        raise HTTPException(503, str(exc))
    except AIError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/generate-email", response_model=GeneratedEmail)
def generate(data: GenerateRequest, db: Database = Depends(get_db), user: dict = Depends(current_user)):
    """Only drafts an email. Sending is a separate, explicit user action."""
    profile = _profile(db, user)
    if not profile.full_name:
        raise HTTPException(422, "Complete at least your name in My Profile before generating an email.")
    try:
        return generate_email(data.job, profile, (data.recipient or data.job.recruiter_email).strip())
    except AINotConfigured as exc:
        raise HTTPException(503, str(exc))
    except AIError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/generate-referral", response_model=GeneratedEmail)
def referral(data: ReferralRequest, db: Database = Depends(get_db), user: dict = Depends(current_user)):
    """Drafts a referral request (mentions job ID + CV). Never sends."""
    profile = _profile(db, user)
    if not profile.full_name:
        raise HTTPException(422, "Complete at least your name in My Profile before generating a message.")
    try:
        return generate_referral(data.job, profile, data.referrer_name, data.recipient.strip())
    except AINotConfigured as exc:
        raise HTTPException(503, str(exc))
    except AIError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/refine-email", response_model=RefinedEmail)
def refine(data: RefineRequest, db: Database = Depends(get_db), user: dict = Depends(current_user)):
    """Rewrites the current draft per the user's instruction (e.g. 'make it shorter'). Never sends."""
    try:
        subject, body = refine_email(data.subject, data.body, data.instruction.strip(), _profile(db, user), data.job)
        return RefinedEmail(subject=subject, body=body)
    except AINotConfigured as exc:
        raise HTTPException(503, str(exc))
    except AIError as exc:
        raise HTTPException(exc.status_code, str(exc))
