"""
repositories.py
All database reading and writing lives in this file.

DESIGN PATTERN: REPOSITORY
--------------------------
A repository is a class that hides HOW data is stored. The rest of the code
(main.py, auth.py, grader.py ...) never writes MongoDB commands. It simply
calls readable methods such as:

    user_repo.find_by_email("ali@gmail.com")
    exam_repo.find_by_code("VV-7K2QP")
    attempt_repo.add_flag(attempt_id, "tab_switch")

Benefits (good points to tell your teacher):
  * MongoDB commands are in ONE place, so changing the database later
    (for example to MySQL) means editing only this file.
  * main.py becomes shorter and easier to read.
  * Each repository has one job: Users, Exams, Chunks or Attempts.

Structure: one BaseRepository with the common methods (find, insert, update,
delete), and four small classes that inherit from it and add their own methods.
"""

from bson import ObjectId
from pymongo import ReplaceOne, ReturnDocument, UpdateOne

from database import Database


class BaseRepository:
    """Common database methods shared by every repository."""

    collection_name = ""   # each child class sets the name of its collection

    def __init__(self):
        self.collection = Database().collection(self.collection_name)

    def find_by_id(self, doc_id):
        return self.collection.find_one({"_id": doc_id})

    def insert(self, document: dict):
        """Save one document and return its new id."""
        return self.collection.insert_one(document).inserted_id

    def update(self, doc_id, fields: dict, extra_filter: dict = None):
        """Change only the given fields of one document ($set)."""
        query = {"_id": doc_id}
        if extra_filter:
            query.update(extra_filter)
        return self.collection.update_one(query, {"$set": fields})

    def delete(self, doc_id):
        self.collection.delete_one({"_id": doc_id})


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
class UserRepository(BaseRepository):
    collection_name = "users"

    def find_by_email(self, email: str):
        return self.collection.find_one({"email": email})

    def find_by_recovery_email(self, email: str):
        return self.collection.find_one({"recovery_email": email})

    def find_admin(self):
        return self.collection.find_one({"role": "admin"})

    def count_by_role(self, role: str):
        return self.collection.count_documents({"role": role})

    def list_newest_first(self):
        return list(self.collection.find().sort("created_at", -1))

    def set_password(self, user_id, password_hash: str):
        self.update(user_id, {"password": password_hash})

    def ensure_unique_email(self):
        """Ask MongoDB to refuse two users with the same email."""
        self.collection.create_index("email", unique=True)


# ---------------------------------------------------------------------------
# Password reset requests ("Forgot password")
# ---------------------------------------------------------------------------
class PasswordResetRepository(BaseRepository):
    collection_name = "password_resets"

    def replace_for_user(self, user_id, token_hash: str, expires_at, created_at):
        """Keep only ONE reset request per user: delete the old one, save the new one."""
        self.collection.delete_many({"user_id": user_id})
        return self.insert({"user_id": user_id, "token_hash": token_hash,
                            "expires_at": expires_at, "created_at": created_at})

    def find_by_token_hash(self, token_hash: str):
        return self.collection.find_one({"token_hash": token_hash})

    def find_for_user(self, user_id):
        return self.collection.find_one({"user_id": user_id})

    def delete_for_user(self, user_id):
        self.collection.delete_many({"user_id": user_id})

    def ensure_auto_cleanup(self):
        """MongoDB deletes expired requests by itself (TTL index)."""
        self.collection.create_index("expires_at", expireAfterSeconds=0)


# ---------------------------------------------------------------------------
# Exams
# ---------------------------------------------------------------------------
class ExamRepository(BaseRepository):
    collection_name = "exams"

    def find_by_code(self, code: str, practice=None):
        query = {"code": code}
        if practice is not None:
            query["practice"] = practice
        return self.collection.find_one(query)

    def list_for_owner(self, owner_id):
        """Real exams (not practice) created by one examiner, newest first."""
        return list(self.collection.find({"owner_id": owner_id, "practice": False})
                    .sort("created_at", -1))

    def count_real_exams(self):
        return self.collection.count_documents({"practice": False})

    def owner_update(self, exam_id, owner_id, fields: dict):
        """Update an exam only if it belongs to this examiner."""
        self.collection.update_one({"_id": exam_id, "owner_id": owner_id}, {"$set": fields})

    def mark_stuck_exams_failed(self, created_before=None):
        """If the server was stopped while a document was still processing,
        that background thread died. Mark those exams as Failed.
        created_before: leave newer exams alone (another server may be working on them)."""
        query = {"status": "Processing"}
        if created_before:
            query["created_at"] = {"$lt": created_before}
        self.collection.update_many(
            query,
            {"$set": {"status": "Failed", "error": "The server restarted while processing. Please delete this exam and upload the document again."}})


# ---------------------------------------------------------------------------
# Chunks (small pieces of each uploaded document)
# ---------------------------------------------------------------------------
class ChunkRepository(BaseRepository):
    collection_name = "chunks"

    def insert_for_exam(self, exam_id, pieces: list):
        self.collection.insert_many(
            [{"exam_id": exam_id, "index": i, "text": piece} for i, piece in enumerate(pieces)])

    def list_for_exam(self, exam_id):
        """The text chunks, without their vectors (smaller and faster)."""
        return list(self.collection.find({"exam_id": exam_id}, {"embedding": 0}))

    def delete_for_exam(self, exam_id):
        self.collection.delete_many({"exam_id": exam_id})

    # ----- Vectors (see vector_store.py) -----
    def ensure_exam_index(self):
        """Lets MongoDB jump straight to the chunks of one exam."""
        self.collection.create_index([("exam_id", 1), ("index", 1)])

    def list_with_vectors(self, exam_id):
        return list(self.collection.find({"exam_id": exam_id}).sort("index", 1))

    def list_without_vector(self, exam_id, model: str):
        """Chunks that have no vector from this embedding model yet."""
        return list(self.collection.find({"exam_id": exam_id, "embedding_model": {"$ne": model}}, {"text": 1}))

    def exams_without_vectors(self, model: str):
        return self.collection.distinct("exam_id", {"embedding_model": {"$ne": model}})

    def save_vectors(self, vectors: list, model: str):
        """vectors: a list of (chunk id, vector) pairs, saved in one request."""
        if vectors:
            self.collection.bulk_write(
                [UpdateOne({"_id": chunk_id}, {"$set": {"embedding": vector, "embedding_model": model}})
                 for chunk_id, vector in vectors], ordered=False)


# ---------------------------------------------------------------------------
# Attempts (one student taking one exam)
# ---------------------------------------------------------------------------
class AttemptRepository(BaseRepository):
    collection_name = "attempts"

    def list_for_exam(self, exam_id):
        return list(self.collection.find({"exam_id": exam_id}).sort("started_at", -1))

    def list_for_student(self, student_id):
        return list(self.collection.find({"student_id": student_id}).sort("started_at", -1))

    def find_for_student_and_exam(self, exam_id, student_id):
        return self.collection.find_one({"exam_id": exam_id, "student_id": student_id})

    def count_for_exam(self, exam_id):
        return self.collection.count_documents({"exam_id": exam_id})

    def count_all(self):
        return self.collection.count_documents({})

    def delete_for_exam(self, exam_id):
        self.collection.delete_many({"exam_id": exam_id})

    def add_flag(self, attempt_id, flag: dict):
        self.collection.update_one({"_id": attempt_id}, {"$push": {"flags": flag}})

    def set_question_fields(self, attempt_id, index: int, fields: dict, only_if_answer=None):
        """Change fields of ONE question inside an attempt, e.g. questions.2.final_score.

        Several threads may grade different questions of the same attempt at the
        same time. Writing only the fields of one question (instead of
        replacing the whole list) means the threads never overwrite each other.

        only_if_answer: write only when the saved answer is still this text.
        Protects against an older, slower grading job overwriting a newer answer.
        """
        changes = {f"questions.{index}.{name}": value for name, value in fields.items()}
        query = {"_id": attempt_id}
        if only_if_answer is not None:
            query[f"questions.{index}.answer"] = only_if_answer
        self.collection.update_one(query, {"$set": changes})


# ---------------------------------------------------------------------------
# FAQs (the fixed questions and answers used by the "Ask Vivi" chatbot)
# ---------------------------------------------------------------------------
class FaqRepository(BaseRepository):
    collection_name = "faqs"

    def list_all(self):
        """Every FAQ in the order it was saved."""
        return list(self.collection.find().sort("order", 1))

    def count(self):
        return self.collection.count_documents({})

    def insert_many(self, faqs: list):
        """Save many FAQs at once (used to fill the empty collection on first start)."""
        if faqs:
            self.collection.insert_many(faqs)

    def replace_answer(self, question: str, old_answer: str, new_answer: str):
        """Update a built-in answer, but only if nobody edited it."""
        self.collection.update_one({"question": question, "answer": old_answer}, {"$set": {"answer": new_answer}})


# ---------------------------------------------------------------------------
# Knowledge (project notes + FAQs with their vectors, used by Vivi)
# ---------------------------------------------------------------------------
class KnowledgeRepository(BaseRepository):
    collection_name = "knowledge"

    def list_all(self):
        return list(self.collection.find())

    def sync(self, new: list, keep_ids: list):
        """Save the new notes and delete the ones that no longer exist."""
        if new:
            self.collection.bulk_write([ReplaceOne({"_id": n["_id"]}, n, upsert=True) for n in new])
        self.collection.delete_many({"_id": {"$nin": keep_ids}})


# ---------------------------------------------------------------------------
# Settings (values the server creates by itself, e.g. the login secret key)
# ---------------------------------------------------------------------------
class SettingsRepository(BaseRepository):
    collection_name = "settings"

    def get_or_create(self, name: str, new_value: str):
        """The saved value, or save new_value first. It is one single database step,
        so two servers starting together still end up with the same value."""
        return self.collection.find_one_and_update(
            {"_id": name}, {"$setOnInsert": {"value": new_value}},
            upsert=True, return_document=ReturnDocument.AFTER)["value"]


# ---------------------------------------------------------------------------
# Wrong logins (stops someone from trying thousands of passwords)
# ---------------------------------------------------------------------------
class LoginAttemptRepository(BaseRepository):
    collection_name = "login_attempts"

    def count(self, key: str, now):
        attempt = self.collection.find_one({"_id": key, "expires_at": {"$gt": now}})
        return attempt["count"] if attempt else 0

    def add(self, key: str, now, expires_at):
        """Count one more wrong login. The count starts again after it expired."""
        self.collection.delete_one({"_id": key, "expires_at": {"$lte": now}})
        self.collection.update_one({"_id": key}, {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": expires_at}},
                                   upsert=True)

    def ensure_auto_cleanup(self):
        self.collection.create_index("expires_at", expireAfterSeconds=0)


# ---------------------------------------------------------------------------
# Ready-to-use repository objects. Other files import these, for example:
#     from repositories import user_repo, exam_repo
# ---------------------------------------------------------------------------
user_repo = UserRepository()
exam_repo = ExamRepository()
chunk_repo = ChunkRepository()
attempt_repo = AttemptRepository()
reset_repo = PasswordResetRepository()
faq_repo = FaqRepository()
knowledge_repo = KnowledgeRepository()
settings_repo = SettingsRepository()
login_attempt_repo = LoginAttemptRepository()


def to_object_id(value: str):
    """Turn the text id sent by the browser into a MongoDB ObjectId.
    Returns None if the text is not a valid id."""
    try:
        return ObjectId(value)
    except Exception:
        return None
