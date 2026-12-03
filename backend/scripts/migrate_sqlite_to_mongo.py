"""One-time copy of the old local SQLite data into MongoDB (MONGODB_URI in ../.env).

Copies: profile (+ the CV PDF from uploads/), email history, and the encrypted Gmail token.
The SQLite file is only read, never changed. Safe to re-run: existing MongoDB data is not overwritten
(profile/token are skipped if already present, emails are matched by idempotency key).

The data is copied into the account of the given Google email, so sign in to the app once first.

Usage (from backend/):
  .venv/bin/python scripts/migrate_sqlite_to_mongo.py --email you@gmail.com            # dry run
  .venv/bin/python scripts/migrate_sqlite_to_mongo.py --email you@gmail.com --apply    # copy
"""
import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bson import Binary  # noqa: E402

from app.db import database, database_name, init_db  # noqa: E402
from app.schemas import PROFILE_FIELDS  # noqa: E402

DEFAULT_SQLITE = Path(__file__).resolve().parent.parent / "job_outreach.db"


def _dt(value):
    if not value:
        return datetime.utcnow()
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite", default=str(DEFAULT_SQLITE))
    parser.add_argument("--email", required=True, help="Google email of the account that owns this data")
    parser.add_argument("--apply", action="store_true", help="actually write to MongoDB")
    args = parser.parse_args()

    src = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)  # read-only
    src.row_factory = sqlite3.Row
    db = database()
    user = db.users.find_one({"email": args.email.strip().lower()})
    if not user:
        sys.exit(f"No user with email {args.email}. Sign in to the app with that Google account once, then re-run.")
    uid = user["_id"]
    print(f"Source: {args.sqlite}\nTarget MongoDB database: {database_name()}\nMode: {'APPLY' if args.apply else 'DRY RUN'}\n")
    if args.apply:
        init_db()

    # Profile + CV
    row = src.execute("SELECT * FROM profiles WHERE id = 1").fetchone()
    if row and db.profile.find_one({"_id": uid}):
        print("Profile: already in MongoDB -> skipped")
    elif row:
        cols = row.keys()
        doc = {f: (row[f] or "") if f in cols else "" for f in PROFILE_FIELDS}
        doc.update(resume_filename=row["resume_filename"] or "", resume_text=row["resume_text"] or "",
                   updated_at=datetime.utcnow())
        pdf_path = Path(row["resume_path"] or "")
        if row["resume_path"] and pdf_path.is_file():
            doc["resume_pdf"] = Binary(pdf_path.read_bytes())
        filled = [f for f in PROFILE_FIELDS if doc[f]]
        print(f"Profile: {len(filled)} filled fields; CV: "
              f"{doc['resume_filename'] + ' (' + str(len(doc['resume_pdf'])) + ' bytes)' if 'resume_pdf' in doc else 'none'}")
        if args.apply:
            db.profile.insert_one({"_id": uid, **doc})

    # Email history
    rows = src.execute("SELECT * FROM email_history ORDER BY id").fetchall()
    copied = skipped = 0
    for r in rows:
        key = r["idempotency_key"] or f"sqlite-{r['id']}"
        if db.emails.find_one({"user_id": uid, "idempotency_key": key}):
            skipped += 1
            continue
        copied += 1
        if args.apply:
            db.emails.insert_one({
                "user_id": uid, "idempotency_key": key, "recipient": r["recipient"], "company": r["company"] or "",
                "job_title": r["job_title"] or "", "subject": r["subject"], "body": r["body"], "status": r["status"],
                "gmail_message_id": r["gmail_message_id"] or "",
                "error_message": (r["error_message"] if "error_message" in r.keys() else "") or "",
                "created_at": _dt(r["created_at"])})
    print(f"Email history: {copied} to copy, {skipped} already present")

    # Gmail token (stays encrypted with the same TOKEN_ENCRYPTION_KEY)
    tok = src.execute("SELECT * FROM oauth_tokens WHERE id = 1").fetchone()
    if not tok or not tok["connected"]:
        print("Gmail token: none")
    elif db.oauth_tokens.find_one({"_id": uid, "connected": True}):
        print("Gmail token: already in MongoDB -> skipped")
    else:
        print(f"Gmail token: connected account {tok['email']} (encrypted)")
        if args.apply:
            db.oauth_tokens.update_one({"_id": uid}, {"$set": {
                "email": tok["email"], "encrypted_token": tok["encrypted_token"], "connected": True,
                "updated_at": datetime.utcnow()}}, upsert=True)

    print("\nDone." if args.apply else "\nDry run only. Re-run with --apply to copy.")


if __name__ == "__main__":
    main()
