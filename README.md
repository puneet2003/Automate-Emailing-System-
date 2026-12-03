# AI Job Outreach Assistant

A local React + FastAPI application for turning a manually pasted hiring post into a reviewed, personalized Gmail outreach email. It never scrapes LinkedIn, guesses recruiter addresses, or sends email until you click **Send email** and confirm.

## What is included

- Gemini structured job-post extraction, validated with Pydantic.
- Editable professional profile. Uploading a PDF CV extracts its text (pypdf) and Gemini maps it to profile fields
  (contact details, skills by category, work experience, education, certifications, projects, links). Only empty
  fields are filled automatically; values that differ from what you already entered are shown for review.
  Scanned (image-only) PDFs are sent to Gemini directly, which reads the page images.
- Profile-to-role skill matching that uses only profile-listed skills.
- Editable AI email drafting and explicit send confirmation.
- Real Gmail OAuth 2.0 and Gmail API delivery, including PDF attachments.
- SQLite email history, encrypted refresh-token storage, and idempotency protection.

## Prerequisites

- Python 3.10+ recommended (Python 3.9 works but is end-of-life).
- Node.js 20+ and npm.
- A Google AI Studio Gemini API key.
- A Google Cloud project with Gmail API enabled.

## Configure secrets

From the project root, copy `.env.example` to `.env` and fill it in. Keep this file private; it is ignored by Git.

```bash
cp .env.example .env
```

Generate the token encryption key locally and place the printed value in `TOKEN_ENCRYPTION_KEY`:

```bash
cd backend
.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Your `.env` should contain values similar to:

```dotenv
GEMINI_API_KEY=your_key
GOOGLE_CLIENT_ID=your_client_id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your_client_secret
GEMINI_MODEL=gemini-3.5-flash
GOOGLE_REDIRECT_URI=http://localhost:8001/api/gmail/callback
DATABASE_URL=sqlite:///./job_outreach.db
FRONTEND_URL=http://localhost:5174
TOKEN_ENCRYPTION_KEY=generated_fernet_key
```

## Gemini setup

1. In [Google AI Studio](https://aistudio.google.com/app/apikey), create an API key for your Google Cloud project.
2. Put it in `GEMINI_API_KEY` in `.env`.
3. Restart the backend after changing `.env`.

## Google OAuth and Gmail setup

1. In [Google Cloud Console](https://console.cloud.google.com/), create/select a project.
2. Enable **Gmail API** under APIs & Services → Library.
3. Configure the OAuth consent screen. For personal/testing use, add your Gmail address as a test user.
4. Create an **OAuth client ID** of type **Web application**.
5. Add this exact authorized redirect URI: `http://localhost:8001/api/gmail/callback`
   (and authorized JavaScript origin `http://localhost:5174`).
6. Copy its client ID and client secret into `.env`.
7. In the app click **Connect Gmail**, authorize the displayed account, then return to the dashboard.

The app requests the narrow `gmail.send` scope plus identity scopes needed to display the connected account. It does not ask for or store your Gmail password. Disconnecting deletes the locally stored encrypted token; you can also revoke the app in your Google Account permissions.

## Run locally

Install backend dependencies once:

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

In terminal 1:

```bash
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8001
```

In terminal 2:

```bash
cd frontend
npm install
npm run dev
```

The frontend always runs on <http://localhost:5174> (`strictPort` in `vite.config.ts`): this must match
`FRONTEND_URL` because the backend's CORS and the post-OAuth redirect use it. API docs are at <http://localhost:8001/docs>.

## Tests and build checks

```bash
cd backend && .venv/bin/pytest
cd frontend && npm run lint && npm run build   # lint = TypeScript type check
```

## Workflow

1. Complete **My Profile** and upload a PDF resume.
2. Paste a hiring post on the dashboard and select **Analyze post**.
3. Review extracted facts. Enter a recipient address manually if the post did not contain one.
4. Generate, edit, and review the email.
5. Connect Gmail if needed, then select **Send email** and approve the browser confirmation.
6. The email is added to history only after Gmail confirms a message ID.

## Notes

- Gemini and Gmail integrations cannot be exercised without your own credentials and explicit Google authorization.
- Tests use a temporary database and mock Gemini/Google; they never send real email.
- The database is upgraded in place at startup (new columns are added; nothing is dropped).
- Gmail OAuth uses state + PKCE stored in the database (survives `--reload` restarts).
- A failed Gmail request is recorded with status `failed` (and can be retried), never as sent. Repeated submissions with the same request key return the original outcome, preventing duplicate API sends.
- This project is intended for local single-user use. Do not expose the backend publicly without adding authentication and HTTPS.
