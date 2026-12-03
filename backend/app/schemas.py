from datetime import datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, EmailStr, Field, model_validator


class JobDetails(BaseModel):
    company_name: str = ""
    job_title: str = ""
    job_id: str = ""   # requisition / job ID, only if explicitly shown in the post or link
    job_url: str = ""  # set by the backend when the user analyzed a link
    recruiter_name: str = ""
    recruiter_email: str = ""
    required_experience: str = ""
    required_skills: List[str] = Field(default_factory=list)
    job_description: str = ""
    application_instructions: str = ""
    additional_contact_details: str = ""
    missing_information: List[str] = Field(default_factory=list)


class AnalyzeRequest(BaseModel):
    """Paste the job text, a job link, or both."""
    post_text: str = Field("", max_length=30000)
    url: str = Field("", max_length=2000)

    @model_validator(mode="after")
    def _need_input(self):
        self.post_text, self.url = self.post_text.strip(), self.url.strip()
        if not self.url and len(self.post_text) < 20:
            raise ValueError("Paste the job description (at least 20 characters) or a job link.")
        return self


# Editable profile fields (the "My Profile" page). Keep in sync with models.Profile
# and frontend/src/App.tsx (PROFILE_FIELDS).
class ProfileInput(BaseModel):
    full_name: str = Field("", max_length=200)
    contact_email: str = Field("", max_length=320)
    phone: str = Field("", max_length=50)
    location: str = Field("", max_length=200)
    current_job_title: str = Field("", max_length=200)
    current_company: str = Field("", max_length=200)
    years_experience: str = Field("", max_length=50)
    professional_summary: str = Field("", max_length=5000)
    technical_skills: str = Field("", max_length=5000)
    work_experience: str = Field("", max_length=20000)
    education: str = Field("", max_length=5000)
    certifications: str = Field("", max_length=5000)
    projects: str = Field("", max_length=20000)
    linkedin_url: str = Field("", max_length=500)
    github_url: str = Field("", max_length=500)
    portfolio_url: str = Field("", max_length=500)


PROFILE_FIELDS = list(ProfileInput.model_fields.keys())


class ProfileOut(ProfileInput):
    resume_filename: str = ""
    has_resume_text: bool = False


# ---- Structured resume extraction (what Gemini returns) -----------------------
# No default values here: older Gemini schema converters reject them, and the
# prompt tells the model to return "" / [] when a fact is not in the resume.

class ResumeExperience(BaseModel):
    job_title: str
    company: str
    location: str
    start_date: str
    end_date: str
    responsibilities: List[str]


class ResumeEducation(BaseModel):
    degree: str
    institution: str
    graduation_year: str
    details: str


class ResumeProject(BaseModel):
    name: str
    description: str
    technologies: List[str]


class ResumeExtraction(BaseModel):
    full_name: str
    email: str
    phone: str
    location: str
    professional_summary: str
    total_years_experience: str
    current_job_title: str
    current_company: str
    programming_languages: List[str]
    frameworks_libraries: List[str]
    databases: List[str]
    tools_technologies: List[str]
    other_skills: List[str]
    work_experience: List[ResumeExperience]
    education: List[ResumeEducation]
    certifications: List[str]
    projects: List[ResumeProject]
    linkedin_url: str
    github_url: str
    portfolio_url: str


class ResumeUploadResult(BaseModel):
    profile: ProfileOut
    ai_status: str  # "ok" | "failed" | "not_configured"
    message: str
    text_source: str  # "pdf_text" | "gemini_vision" (scanned PDF)
    applied_fields: List[str] = Field(default_factory=list)
    # Fields where the resume differs from a value the user already has.
    # Not applied automatically; the UI lets the user accept them.
    suggestions: Dict[str, str] = Field(default_factory=dict)


# ---- Email generation / sending ----------------------------------------------

class GenerateRequest(BaseModel):
    job: JobDetails
    recipient: str = ""


class GeneratedEmail(BaseModel):
    recipient: str = ""
    subject: str
    body: str
    company: str = ""
    job_title: str = ""
    match_summary: str = ""


class ReferralRequest(BaseModel):
    job: JobDetails
    referrer_name: str = Field("", max_length=200)
    recipient: str = Field("", max_length=320)


class RefineRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=998)
    body: str = Field(min_length=1, max_length=20000)
    instruction: str = Field(min_length=2, max_length=500)
    job: Optional[JobDetails] = None


class RefinedEmail(BaseModel):
    subject: str
    body: str


class SendRequest(BaseModel):
    recipient: EmailStr
    subject: str = Field(min_length=1, max_length=998)
    body: str = Field(min_length=1, max_length=20000)
    company: str = ""
    job_title: str = ""
    attach_resume: bool = True
    idempotency_key: str = Field(min_length=8, max_length=100)


class HistoryOut(BaseModel):
    id: str
    recipient: str
    company: str
    job_title: str
    subject: str
    body: str
    status: str
    gmail_message_id: str
    error_message: str = ""
    created_at: datetime
    model_config = {"from_attributes": True}
