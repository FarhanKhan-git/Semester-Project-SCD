"""
main.py
The VivaVoice server (Python + FastAPI).

It does two jobs:
  1. Serves the HTML/CSS pages from the "frontend" folder.
  2. Provides an API (/api/...) that the pages call to read and save data
     in the local MongoDB database.

Run it from inside the backend folder:
    uvicorn main:app --reload
Then open http://localhost:8000 in Chrome.

HOW THE BACKEND FILES WORK TOGETHER
-----------------------------------
    main.py          -> the routes (this file): receives requests, checks the input
    auth.py          -> passwords (bcrypt) and login tokens (JWT)
    repositories.py  -> ALL database commands (Repository pattern)
    database.py      -> the one MongoDB connection (Singleton pattern)
    ai_engine.py     -> question generation and grading (Strategy + Factory patterns)
    grader.py        -> grades answers in worker threads (Threads)
    ingestion.py     -> processes uploaded documents in a background thread (Threads)
    documents.py     -> reads PDF/DOCX/TXT files and splits them into chunks
    embeddings.py    -> turns text into vectors with a local AI model (RAG)
    vector_store.py  -> the vector database: saves and searches vectors in MongoDB (RAG)
    vivi_rag.py      -> the chatbot's brain: FAQs, project notes and Groq (RAG)
    rag_setup.py     -> prepares the RAG parts in a background thread at startup

MAP OF THIS FILE (search for these headings)
    1. Settings and small helpers
    2. Input validation helpers
    3. Startup (default admin account)
    4. Accounts: register, login, me, forgot password, reset password
    5. Exams (examiner)
    6. Attempts (student takes the exam)
    7. Admin
    7b. "Ask Vivi" chatbot (WebSocket -> socket server)
    8. Serving the web pages
"""

import datetime
import hashlib
import random
import re
import secrets
import string
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import (Depends, FastAPI, File, Form, HTTPException, Request, UploadFile,
                     WebSocket, WebSocketDisconnect)
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

import config   # must come first: it loads the .env file
import chatbot_client
import ingestion
import mailer
import rag_setup
from ai_engine import get_engine
from auth import (check_password, create_token, current_user, hash_password,
                  password_problems, require_role, use_saved_secret_key)
from chatbot_server import seed_faqs, start_chatbot_server, update_old_answers
from database import to_json
from grader import grading_service
from repositories import (attempt_repo, chunk_repo, exam_repo, faq_repo, login_attempt_repo,
                          reset_repo, settings_repo, to_object_id, user_repo)
from vector_store import vector_store

app = FastAPI(title="VivaVoice API")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


# ===========================================================================
# 1. SETTINGS AND SMALL HELPERS
# ===========================================================================
# Limits used by the validation below. Change a number here to change the rule.
MIN_QUESTIONS, MAX_QUESTIONS = 3, 15          # questions per exam
MIN_SECONDS, MAX_SECONDS = 15, 600            # time allowed per answer
MAX_FILE_MB = 4 if config.ON_VERCEL else 20   # largest upload (Vercel allows 4.5 MB in total)
MAX_ANSWER_CHARS = 5000                       # longest answer text
DIFFICULTIES = ("Easy", "Medium", "Hard")
ALLOWED_EXTENSIONS = (".pdf", ".docx", ".txt")

# Regular expressions (patterns) for text checks
NAME_PATTERN = r"[A-Za-z][A-Za-z .'-]+"                                  # letters only
EMAIL_PATTERN = r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}"   # name@site.com
EXAM_CODE_PATTERN = r"VV-[A-Z0-9]{5}"                                    # VV-7K2QP

# Forgot-password settings
RESET_MINUTES = 15          # a reset link stops working after this many minutes
RESET_COOLDOWN_SECONDS = 60 # one reset email per account per minute

# Wrong logins allowed in LOGIN_BLOCK_MINUTES, then that person has to wait
MAX_WRONG_LOGINS = 8              # for one account from one address
MAX_WRONG_LOGINS_PER_ADDRESS = 40 # for all accounts together (a class can share one address)
LOGIN_BLOCK_MINUTES = 10


def now():
    """Current time (UTC) used for created_at / started_at."""
    return datetime.datetime.utcnow()


def oid(value: str):
    """Convert the id text from the browser into a MongoDB id, or answer 404."""
    object_id = to_object_id(value)
    if object_id is None:
        raise HTTPException(404, "Not found.")
    return object_id


# ===========================================================================
# 2. INPUT VALIDATION HELPERS
# ===========================================================================
@app.exception_handler(RequestValidationError)
async def friendly_validation_error(request: Request, error: RequestValidationError):
    """FastAPI normally sends a long technical error when a value has the wrong
    type (for example letters in a number field). Send a short message instead,
    in the same {"detail": "..."} shape the pages already know how to show."""
    fields = ", ".join(str(e["loc"][-1]) for e in error.errors())
    return JSONResponse(status_code=400, content={"detail": f"Please check these fields: {fields}."})


def clean_text(value: str, label: str, max_length: int = 100, required: bool = True) -> str:
    """Trim spaces and make sure a text field is not empty or too long."""
    value = (value or "").strip()
    if required and not value:
        raise HTTPException(400, f"{label} cannot be empty.")
    if len(value) > max_length:
        raise HTTPException(400, f"{label} must be at most {max_length} characters.")
    return value


def check_number_range(value: int, label: str, low: int, high: int) -> int:
    """Make sure a number is inside the allowed range."""
    if not low <= value <= high:
        raise HTTPException(400, f"{label} must be between {low} and {high}.")
    return value


def check_difficulty(difficulty: str) -> str:
    if difficulty not in DIFFICULTIES:
        raise HTTPException(400, "Difficulty must be Easy, Medium or Hard.")
    return difficulty


def check_file_type(file_name: str):
    if not (file_name or "").lower().endswith(ALLOWED_EXTENSIONS):
        raise HTTPException(400, "Only PDF, DOCX or TXT files are allowed.")


# ===========================================================================
# 3. STARTUP (runs once when the server starts)
# ===========================================================================
def prepare_admin(admin):
    """Create the admin the first time. With ADMIN_PASSWORD in the settings the admin
    always has that password. Admin@123 is only for the laptop: everybody can read it
    on GitHub, so the online version never uses it."""
    password = config.get_setting("ADMIN_PASSWORD")
    if password and password_problems(password):
        print("[startup] ADMIN_PASSWORD is too weak, it needs " + ", ".join(password_problems(password)) + ".")
        password = ""
    if admin:
        if password and not check_password(password, admin["password"]):
            user_repo.set_password(admin["_id"], hash_password(password))
            print("[startup] The admin password was changed to ADMIN_PASSWORD.")
        return
    if not password and config.ON_VERCEL:
        print("[startup] No admin account: set a strong ADMIN_PASSWORD in the Vercel settings and redeploy.")
        return
    try:
        user_repo.insert({
            "name": "System Admin",
            "email": "admin@vivavoice.local",
            "password": hash_password(password or "Admin@123"),
            "role": "admin",
            "created_at": now(),
        })
    except DuplicateKeyError:
        pass   # another copy of the server created it at the same moment


@app.on_event("startup")
def prepare_database():
    # 3a. Check that MongoDB is running
    try:
        admin = user_repo.find_admin()
    except Exception as error:
        if config.ON_VERCEL:
            # The reason, e.g. "bad auth : authentication failed" (it never contains the password)
            reason = str(error).split(", full error")[0][:300]
            print(f"*** Cannot connect to MongoDB Atlas ({type(error).__name__}: {reason}). Check MONGO_URL "
                  "in the Vercel settings and that Atlas allows 0.0.0.0/0 under Network Access. ***")
        else:
            print("\n*** Cannot connect to MongoDB at mongodb://localhost:27017 ***")
            print("*** Start the MongoDB service on your laptop, then run the server again. ***\n")
        raise

    # 3a2. Show which AI engine is active (keyword / groq)
    get_engine()

    # 3b. Two accounts can never share one email (MongoDB enforces it)
    try:
        user_repo.ensure_unique_email()
    except Exception as error:
        print("[startup] Could not create the unique email index:", error)

    # 3c. The admin account and the key that signs the logins
    prepare_admin(admin)
    use_saved_secret_key(settings_repo)

    # 3d. Exams left in "Processing" by a server restart can never finish. On Vercel
    #     another copy of the server may still be working on a new one.
    exam_repo.mark_stuck_exams_failed(
        now() - datetime.timedelta(minutes=10) if config.ON_VERCEL else None)

    # 3e. Let MongoDB delete expired password-reset requests by itself
    try:
        reset_repo.ensure_auto_cleanup()
        login_attempt_repo.ensure_auto_cleanup()
    except Exception as error:
        print("[startup] Could not create the reset cleanup index:", error)

    # 3f. "Ask Vivi" chatbot: copy faqs.json into MongoDB the first time,
    #     then start the socket server (its own port, in a background thread)
    added = seed_faqs(faq_repo)
    if added:
        print(f"[startup] Saved {added} chatbot FAQs in MongoDB.")
    update_old_answers(faq_repo)
    start_chatbot_server()

    # 3g. RAG: load the embedding model and create missing vectors in a thread,
    #     so the website opens immediately
    try:
        chunk_repo.ensure_exam_index()
    except Exception as error:
        print("[startup] Could not create the chunk index:", error)
    threading.Thread(target=rag_setup.prepare, name="rag-setup", daemon=True).start()


# ===========================================================================
# 4. ACCOUNTS: register, login, me
# ===========================================================================
class RegisterBody(BaseModel):
    name: str
    email: str
    password: str
    role: str  # "examiner" or "student"
    recovery_email: str = ""


class LoginBody(BaseModel):
    email: str
    password: str


def public_user(user):
    """A user as sent to the browser (the password hash is removed)."""
    user = to_json(user)
    user.pop("password", None)
    return user


@app.post("/api/register")
def register(body: RegisterBody):
    # --- validate every field before touching the database ---
    if body.role not in ("examiner", "student"):
        raise HTTPException(400, "Role must be examiner or student.")

    name = clean_text(body.name, "Name", 60)
    if not re.fullmatch(NAME_PATTERN, name):
        raise HTTPException(400, "Name must contain letters only (no numbers).")

    email = clean_text(body.email, "Email", 254).lower()
    if not re.fullmatch(EMAIL_PATTERN, email):
        raise HTTPException(400, "Enter a valid email address, for example name@gmail.com.")

    recovery_email = clean_text(body.recovery_email, "Recovery email", 254).lower()
    if not re.fullmatch(EMAIL_PATTERN, recovery_email):
        raise HTTPException(400, "Enter a valid recovery email address, for example name@gmail.com.")
    if recovery_email == email:
        raise HTTPException(400, "Recovery email must be different from your main email.")

    missing = password_problems(body.password)
    if missing:
        raise HTTPException(400, "Password must contain " + ", ".join(missing) + ".")
    if len(body.password) > 64:
        raise HTTPException(400, "Password must be at most 64 characters.")

    if user_repo.find_by_email(email):
        raise HTTPException(400, "An account with this email already exists.")

    # --- save the new user (the password is saved as a hash, never as text) ---
    try:
        user_id = user_repo.insert({
            "name": name,
            "email": email,
            "recovery_email": recovery_email,
            "password": hash_password(body.password),
            "role": body.role,
            "created_at": now(),
        })
    except DuplicateKeyError:
        # Two people registered the same email at the same moment
        raise HTTPException(400, "An account with this email already exists.")

    user = user_repo.find_by_id(user_id)
    return {"token": create_token(str(user["_id"]), user["role"]), "user": public_user(user)}


def client_address(request: Request) -> str:
    """The visitor's internet address. Vercel sits in front of the app and passes it on."""
    if config.ON_VERCEL:
        return request.headers.get("x-real-ip", "unknown")
    return request.client.host if request.client else "unknown"


@app.post("/api/login")
def login(body: LoginBody, request: Request):
    email = body.email.strip().lower()
    address = client_address(request)
    limits = {f"{address} {email[:254]}": MAX_WRONG_LOGINS, address: MAX_WRONG_LOGINS_PER_ADDRESS}
    if any(login_attempt_repo.count(key, now()) >= limit for key, limit in limits.items()):
        raise HTTPException(429, f"Too many wrong logins. Please wait {LOGIN_BLOCK_MINUTES} minutes.")

    user = user_repo.find_by_email(email)
    # The same message is used for "no such email" and "wrong password" on purpose,
    # so nobody can find out which emails are registered.
    if not user or len(body.password) > 64 or not check_password(body.password, user["password"]):
        for key in limits:
            login_attempt_repo.add(key, now(), now() + datetime.timedelta(minutes=LOGIN_BLOCK_MINUTES))
        raise HTTPException(400, "Incorrect email or password.")
    return {"token": create_token(str(user["_id"]), user["role"]), "user": public_user(user)}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return public_user(user)


@app.get("/api/limits")
def limits_for_pages():
    """The upload limit (it is smaller on Vercel), shown on the upload pages."""
    return {"max_file_mb": MAX_FILE_MB}


# ---------------------------------------------------------------------------
# Forgot password: 1) ask for a link  2) open the link and choose a new password
#
#   The server never stores the link itself. It stores only a SHA-256 hash of
#   the secret token, so even someone who reads the database cannot use it.
#   Each link works once and expires after RESET_MINUTES.
# ---------------------------------------------------------------------------
class ForgotBody(BaseModel):
    email: str


class ResetBody(BaseModel):
    token: str
    password: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@app.post("/api/forgot-password")
def forgot_password(body: ForgotBody, request: Request):
    email = clean_text(body.email, "Email", 254).lower()
    if not re.fullmatch(EMAIL_PATTERN, email):
        raise HTTPException(400, "Enter a valid email address, for example name@gmail.com.")

    # The answer is ALWAYS the same, whether the email exists or not.
    # Otherwise strangers could use this form to find out who is registered.
    answer = {"ok": True, "message": "If this email is registered, a reset link has been sent. It is valid for "
                                     f"{RESET_MINUTES} minutes."}

    # The user may type the main email OR the recovery email
    user = user_repo.find_by_email(email) or user_repo.find_by_recovery_email(email)
    if not user:
        return answer

    # Limit: at most one email per account per minute
    previous = reset_repo.find_for_user(user["_id"])
    if previous and (now() - previous["created_at"]).total_seconds() < RESET_COOLDOWN_SECONDS:
        return answer

    # Create a random secret token and save only its hash
    token = secrets.token_urlsafe(32)
    reset_repo.replace_for_user(
        user["_id"], hash_token(token),
        expires_at=now() + datetime.timedelta(minutes=RESET_MINUTES), created_at=now())

    # Build the link (it opens reset-password.html) and email it IN A BACKGROUND THREAD
    base_url = str(request.base_url).rstrip("/")
    if config.ON_VERCEL:
        base_url = base_url.replace("http://", "https://", 1)
    link = f"{base_url}/reset-password.html?token={token}"
    # The reset link goes to the recovery email (old accounts without one use the main email)
    mailer.send_in_background(
        user.get("recovery_email") or user["email"],
        "Reset your VivaVoice password",
        f"Hello {user['name']},\n\n"
        "We received a request to reset your VivaVoice password.\n"
        f"Open this link within {RESET_MINUTES} minutes to choose a new password:\n\n"
        f"{link}\n\n"
        "If you did not ask for this, you can ignore this email. Your password stays the same.\n")
    return answer


@app.post("/api/reset-password")
def reset_password(body: ResetBody):
    # Find the request that belongs to this token
    record = reset_repo.find_by_token_hash(hash_token(body.token.strip()))
    if not record or record["expires_at"] < now():
        raise HTTPException(400, "This reset link is invalid or has expired. Please request a new one.")

    # The new password must follow the same rules as registration
    missing = password_problems(body.password)
    if missing:
        raise HTTPException(400, "Password must contain " + ", ".join(missing) + ".")
    if len(body.password) > 64:
        raise HTTPException(400, "Password must be at most 64 characters.")

    # Save the new password (as a hash) and make the link unusable
    user_repo.set_password(record["user_id"], hash_password(body.password))
    reset_repo.delete_for_user(record["user_id"])
    return {"ok": True, "message": "Your password was changed. You can log in now."}


# ===========================================================================
# 5. EXAMS (created by the examiner)
# ===========================================================================
def new_exam_code():
    """Make a random code such as VV-7K2QP that no other exam is using."""
    while True:
        code = "VV-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
        if not exam_repo.find_by_code(code):
            return code


def create_exam_record(owner, title, course, num_questions, difficulty,
                       time_per_answer, file_name, practice=False):
    """Save the exam settings. The status is "Processing" until the document
    has been read and split into chunks (see ingestion.py)."""
    return exam_repo.insert({
        "title": title,
        "course": course,
        "owner_id": owner["_id"],
        "owner_name": owner["name"],
        "code": new_exam_code(),
        "num_questions": num_questions,    # corrected later if the document is short
        "difficulty": difficulty,
        "time_per_answer": time_per_answer,
        "file_name": file_name,
        "word_count": 0,                   # filled in by the background thread
        "chunk_count": 0,
        "status": "Processing",
        "published": practice,             # practice results are visible immediately
        "practice": practice,
        "created_at": now(),
    })


@app.post("/api/exams")
async def create_exam(
    title: str = Form(...),
    course: str = Form(""),
    num_questions: int = Form(5),
    difficulty: str = Form("Medium"),
    time_per_answer: int = Form(90),
    file: UploadFile = File(...),
    user=Depends(current_user),
):
    require_role(user, "examiner")

    # --- validate the form ---
    title = clean_text(title, "Exam title", 100)
    course = clean_text(course, "Course", 100, required=False)
    check_number_range(num_questions, "Number of questions", MIN_QUESTIONS, MAX_QUESTIONS)
    check_number_range(time_per_answer, "Time per answer (seconds)", MIN_SECONDS, MAX_SECONDS)
    check_difficulty(difficulty)
    check_file_type(file.filename)

    # --- validate the file ---
    data = await file.read()
    if not data:
        raise HTTPException(400, "The uploaded file is empty.")
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise HTTPException(400, f"File is larger than {MAX_FILE_MB} MB.")

    # --- save the exam, then process the document in a BACKGROUND THREAD ---
    exam_id = create_exam_record(user, title, course, num_questions, difficulty,
                                 time_per_answer, file.filename)
    # (on Vercel this finishes the work first, so it must not block the other visitors)
    await run_in_threadpool(ingestion.start_in_background, exam_id, file.filename, data, num_questions)

    # The browser gets this answer immediately and then checks the status
    # again every 2 seconds until it changes from "Processing" to "Active".
    return to_json(exam_repo.find_by_id(exam_id))


@app.get("/api/exams")
def my_exams(user=Depends(current_user)):
    """The examiner's exams (shown on the dashboard)."""
    require_role(user, "examiner")
    result = []
    for exam in exam_repo.list_for_owner(user["_id"]):
        item = to_json(exam)
        item["attempt_count"] = attempt_repo.count_for_exam(exam["_id"])
        result.append(item)
    return result


@app.get("/api/exams/{exam_id}")
def exam_details(exam_id: str, user=Depends(current_user)):
    """One exam with all of its attempts (the examiner's detail page)."""
    exam = exam_repo.find_by_id(oid(exam_id))
    if not exam or (exam["owner_id"] != user["_id"] and user["role"] != "admin"):
        raise HTTPException(404, "Exam not found.")
    item = to_json(exam)
    item["attempts"] = [summary(a) for a in attempt_repo.list_for_exam(exam["_id"])]
    return item


@app.post("/api/exams/{exam_id}/publish")
def publish_results(exam_id: str, user=Depends(current_user)):
    """Let students see their scores."""
    require_role(user, "examiner")
    exam_repo.owner_update(oid(exam_id), user["_id"], {"published": True})
    return {"ok": True}


@app.post("/api/exams/{exam_id}/close")
def close_exam(exam_id: str, user=Depends(current_user)):
    """Stop new students from joining."""
    require_role(user, "examiner")
    exam_repo.owner_update(oid(exam_id), user["_id"], {"status": "Closed"})
    return {"ok": True}


@app.delete("/api/exams/{exam_id}")
def delete_exam(exam_id: str, user=Depends(current_user)):
    """Delete the exam together with its chunks and all student attempts."""
    require_role(user, "examiner", "admin")
    exam = exam_repo.find_by_id(oid(exam_id))
    if not exam or (exam["owner_id"] != user["_id"] and user["role"] != "admin"):
        raise HTTPException(404, "Exam not found.")
    chunk_repo.delete_for_exam(exam["_id"])      # the vectors are inside the chunks
    vector_store.forget(exam["_id"])
    attempt_repo.delete_for_exam(exam["_id"])
    exam_repo.delete(exam["_id"])
    return {"ok": True}


# ===========================================================================
# 6. ATTEMPTS (a student takes the exam)
# ===========================================================================
def summary(attempt):
    """Short version of an attempt, used in tables."""
    answered = [q for q in attempt["questions"] if q.get("answer") is not None]
    total = sum(q.get("final_score", 0) or 0 for q in answered)
    return {
        "id": str(attempt["_id"]),
        "exam_id": str(attempt["exam_id"]),
        "exam_title": attempt.get("exam_title", ""),
        "student_name": attempt["student_name"],
        "status": attempt["status"],
        "score": total,
        "max_score": 10 * len(attempt["questions"]),
        "flags": len(attempt.get("flags", [])),
        "started_at": attempt["started_at"].isoformat(),
        "practice": attempt.get("practice", False),
    }


def start_attempt_for(exam, student):
    """Create the student's personal copy of the exam with random questions."""
    # Pick different random chunks for every student (fairness + anti-cheating).
    # The vectors make sure that the chunks are about different topics.
    all_chunks = chunk_repo.list_for_exam(exam["_id"])
    picked = vector_store.pick_different(exam["_id"], all_chunks, exam["num_questions"])

    # Ask the AI engine (Strategy pattern) for one question per chunk
    written = get_engine().generate_questions([c["text"] for c in picked], exam["difficulty"])
    questions = [{
        "number": i + 1,
        "chunk_index": c["index"],
        "source": c["text"],
        "question": question,
        "answer": None,
    } for i, (c, question) in enumerate(zip(picked, written))]

    attempt_id = attempt_repo.insert({
        "exam_id": exam["_id"],
        "exam_title": exam["title"],
        "student_id": student["_id"],
        "student_name": student["name"],
        "questions": questions,
        "flags": [],
        "status": "In Progress",
        "practice": exam.get("practice", False),
        "started_at": now(),
    })
    return str(attempt_id)


class JoinBody(BaseModel):
    code: str


@app.post("/api/attempts/start")
def start_attempt(body: JoinBody, user=Depends(current_user)):
    """A student joins an exam with the code from the examiner."""
    require_role(user, "student")

    code = body.code.strip().upper()
    if not re.fullmatch(EXAM_CODE_PATTERN, code):
        raise HTTPException(400, "The exam code looks like VV-7K2QP. Please check it.")

    exam = exam_repo.find_by_code(code, practice=False)
    if not exam:
        raise HTTPException(404, "No exam found with this code.")
    if exam["status"] == "Processing":
        raise HTTPException(400, "This exam is still being prepared. Please try again in a moment.")
    if exam["status"] != "Active":
        raise HTTPException(400, "This exam is closed.")
    if attempt_repo.find_for_student_and_exam(exam["_id"], user["_id"]):
        raise HTTPException(400, "You have already taken this exam.")
    return {"attempt_id": start_attempt_for(exam, user)}


@app.post("/api/practice")
async def start_practice(
    difficulty: str = Form("Medium"),
    num_questions: int = Form(5),
    file: UploadFile = File(...),
    user=Depends(current_user),
):
    """Practice Mode: the student uploads their own document."""
    require_role(user, "student")
    check_difficulty(difficulty)
    check_number_range(num_questions, "Number of questions", MIN_QUESTIONS, MAX_QUESTIONS)
    check_file_type(file.filename)
    data = await file.read()
    if not data:
        raise HTTPException(400, "The uploaded file is empty.")
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise HTTPException(400, f"File is larger than {MAX_FILE_MB} MB.")

    exam_id = create_exam_record(user, "Practice: " + file.filename, "Practice Mode",
                                 num_questions, difficulty, 120, file.filename, practice=True)

    # Practice has to wait for the chunks (the exam starts at once), so the
    # request waits for the processing. It runs in a worker thread, so other
    # visitors are not blocked meanwhile.
    await run_in_threadpool(ingestion.process_document, exam_id, file.filename, data, num_questions)

    exam = exam_repo.find_by_id(exam_id)
    if exam["status"] != "Active":
        reason = exam.get("error", "The document could not be processed.")
        exam_repo.delete(exam_id)
        raise HTTPException(400, reason)
    return {"attempt_id": await run_in_threadpool(start_attempt_for, exam, user)}


def get_attempt(attempt_id, user):
    """Load an attempt and check that this user is allowed to see it."""
    attempt = attempt_repo.find_by_id(oid(attempt_id))
    if not attempt:
        raise HTTPException(404, "Attempt not found.")
    exam = exam_repo.find_by_id(attempt["exam_id"])
    is_student = attempt["student_id"] == user["_id"]
    is_examiner = exam and exam["owner_id"] == user["_id"]
    if not (is_student or is_examiner or user["role"] == "admin"):
        raise HTTPException(403, "Not allowed.")
    return attempt, exam, is_student


@app.get("/api/attempts/{attempt_id}/exam-room")
def exam_room_data(attempt_id: str, user=Depends(current_user)):
    """What the student sees DURING the exam: questions only, no sources or scores."""
    attempt, exam, is_student = get_attempt(attempt_id, user)
    if not is_student:
        raise HTTPException(403, "Only the student can open the exam room.")
    return {
        "exam_title": exam["title"],
        "time_per_answer": exam["time_per_answer"],
        "status": attempt["status"],
        "questions": [{"number": q["number"], "question": q["question"],
                       "answered": q["answer"] is not None} for q in attempt["questions"]],
    }


class AnswerBody(BaseModel):
    number: int
    answer: str
    typed: bool = False
    seconds_taken: int = 0


@app.post("/api/attempts/{attempt_id}/answer")
def submit_answer(attempt_id: str, body: AnswerBody, user=Depends(current_user)):
    """Save the student's answer and start grading it IN A WORKER THREAD."""
    attempt, exam, is_student = get_attempt(attempt_id, user)
    if not is_student or attempt["status"] != "In Progress":
        raise HTTPException(400, "This exam is not in progress.")

    # Validate the question number and the answer text
    index = body.number - 1
    if not 0 <= index < len(attempt["questions"]):
        raise HTTPException(400, "Invalid question number.")
    answer = body.answer.strip()
    if len(answer) > MAX_ANSWER_CHARS:
        raise HTTPException(400, f"The answer is too long (at most {MAX_ANSWER_CHARS} characters).")

    # 1) Save the answer straight away. Grading is marked "Pending".
    attempt_repo.set_question_fields(attempt["_id"], index, {
        "answer": answer,
        "typed": body.typed,
        "seconds_taken": max(0, min(body.seconds_taken, MAX_SECONDS)),
        "overridden": False,
        "grading": "Pending",
    })

    # 2) Hand the grading job to the thread pool and reply immediately.
    #    The worker thread saves the score a moment later (see grader.py).
    grading_service.submit(attempt["_id"], index, answer, attempt["questions"][index]["source"],
                           attempt["questions"][index]["question"],
                           exam["_id"], attempt["questions"][index]["chunk_index"])
    return {"ok": True}


class FlagBody(BaseModel):
    type: str


@app.post("/api/attempts/{attempt_id}/flag")
def add_flag(attempt_id: str, body: FlagBody, user=Depends(current_user)):
    """Record an integrity event, for example the student switched tabs."""
    attempt, exam, is_student = get_attempt(attempt_id, user)
    if not is_student:
        raise HTTPException(403, "Only the student can raise a flag.")
    flag_type = clean_text(body.type, "Flag type", 30)
    attempt_repo.add_flag(attempt["_id"], {"type": flag_type, "time": now().isoformat()})
    return {"ok": True}


@app.post("/api/attempts/{attempt_id}/finish")
def finish_attempt(attempt_id: str, user=Depends(current_user)):
    """The student has answered everything."""
    attempt, exam, is_student = get_attempt(attempt_id, user)
    if not is_student:
        raise HTTPException(403, "Only the student can finish the exam.")

    # Wait until the worker threads have graded every answer of this attempt,
    # so the result is complete the moment it is marked Completed.
    grading_service.wait_for(attempt["_id"])

    attempt_repo.update(attempt["_id"], {"status": "Completed", "finished_at": now()})
    return {"ok": True}


@app.get("/api/attempts/{attempt_id}")
def attempt_result(attempt_id: str, user=Depends(current_user)):
    """Full result. Students only see it after the examiner publishes it."""
    attempt, exam, is_student = get_attempt(attempt_id, user)
    if is_student and not exam.get("published"):
        return {"published": False, "exam_title": exam["title"], "status": attempt["status"]}
    item = summary(attempt)
    item.update({
        "published": True,
        "questions": attempt["questions"],
        "flag_list": attempt.get("flags", []),
        "difficulty": exam["difficulty"],
        "file_name": exam["file_name"],
        "can_override": (not is_student) and exam["owner_id"] == user["_id"],
    })
    return item


class OverrideBody(BaseModel):
    number: int
    score: int


@app.post("/api/attempts/{attempt_id}/override")
def override_score(attempt_id: str, body: OverrideBody, user=Depends(current_user)):
    """The examiner changes the score the AI gave to one answer."""
    attempt, exam, is_student = get_attempt(attempt_id, user)
    if exam["owner_id"] != user["_id"]:
        raise HTTPException(403, "Only the examiner can change scores.")
    check_number_range(body.score, "Score", 0, 10)
    index = body.number - 1
    if not 0 <= index < len(attempt["questions"]):
        raise HTTPException(400, "Invalid question number.")

    question = attempt["questions"][index]
    attempt_repo.set_question_fields(attempt["_id"], index, {
        "final_score": body.score,
        "overridden": body.score != question.get("ai_score"),
    })
    return {"ok": True}


@app.get("/api/my-attempts")
def my_attempts(user=Depends(current_user)):
    """The student's own exams (shown on the student dashboard)."""
    require_role(user, "student")
    result = []
    for a in attempt_repo.list_for_student(user["_id"]):
        item = summary(a)
        exam = exam_repo.find_by_id(a["exam_id"])
        item["published"] = bool(exam and exam.get("published"))
        result.append(item)
    return result


# ===========================================================================
# 7. ADMIN
# ===========================================================================
@app.get("/api/admin/overview")
def admin_overview(user=Depends(current_user)):
    """Numbers and the list of users for the Admin Panel."""
    require_role(user, "admin")
    return {
        "examiners": user_repo.count_by_role("examiner"),
        "students": user_repo.count_by_role("student"),
        "exams": exam_repo.count_real_exams(),
        "attempts": attempt_repo.count_all(),
        "users": [public_user(u) for u in user_repo.list_newest_first()],
    }


@app.delete("/api/admin/users/{user_id}")
def delete_user(user_id: str, user=Depends(current_user)):
    require_role(user, "admin")
    if oid(user_id) == user["_id"]:
        raise HTTPException(400, "You cannot delete your own account.")
    user_repo.delete(oid(user_id))
    return {"ok": True}


# ===========================================================================
# 7b. "ASK VIVI" CHATBOT
# ===========================================================================
# The chat widget (js/chatbot.js) opens a WebSocket to /ws/chat. A browser
# cannot open a raw TCP socket, so this route passes each question on to the
# chatbot socket server (chatbot_server.py) as a socket CLIENT and sends the
# answer back to the page. Anyone can use it, no login needed.
CHAT_MESSAGES_PER_MINUTE = 20   # for one open chat


@app.websocket("/ws/chat")
async def chat(websocket: WebSocket):
    await websocket.accept()
    times = deque()              # when the last messages arrived
    try:
        while True:
            question = (await websocket.receive_text())[:chatbot_client.MAX_QUESTION_CHARS]
            while times and time.monotonic() - times[0] > 60:
                times.popleft()
            if len(times) >= CHAT_MESSAGES_PER_MINUTE:
                await websocket.send_json({"answer": "That was a lot of questions! Please wait a minute.",
                                           "question": None, "suggestions": []})
                continue
            times.append(time.monotonic())
            try:
                # ask() waits on a socket, so run it in a worker thread (keeps the server responsive)
                reply = await run_in_threadpool(chatbot_client.ask, question)
            except (OSError, ValueError):
                reply = {"answer": "Vivi is offline right now. Please try again in a moment.",
                         "question": None, "suggestions": []}
            await websocket.send_json(reply)
    except WebSocketDisconnect:
        pass   # the user closed the page


# ===========================================================================
# 8. SERVING THE WEB PAGES
# ===========================================================================
# This must be the LAST line so the /api routes above are matched first.
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
