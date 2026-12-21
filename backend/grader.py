"""
grader.py
THREADS (part 1 of 2): grading answers in the background.

THE PROBLEM
-----------
Grading an answer can be slow, especially when it is sent to an AI service
like Gemini (a few seconds each). If the server graded inside the request, the
student would stare at a frozen screen after every answer.

THE SOLUTION
------------
A "thread pool": a small team of worker threads that wait for jobs.

    1. The student submits an answer.
    2. main.py saves the answer and hands a grading JOB to the pool.
    3. The server replies "OK" immediately, so the student moves on at once.
    4. A worker thread grades the answer and saves the score by itself.
    5. When the student finishes the exam, the server waits (wait_for) until
       all of that student's jobs are done, and only then marks it Completed.

Python tools used:
    ThreadPoolExecutor -> creates and manages the worker threads
    Future             -> a "receipt" for a job that is still running
    threading.Lock     -> stops two threads changing the same dictionary at once
"""

import threading
from concurrent.futures import ThreadPoolExecutor, wait

import config
from ai_engine import get_engine
from repositories import attempt_repo
from vector_store import vector_store

# How many answers can be graded at the same time (change here)
WORKER_THREADS = 4

# Longest time (seconds) finishing an exam will wait for grading to complete
MAX_WAIT_SECONDS = 30


class GradingService:
    """Owns the worker threads and remembers which jobs are still running."""

    def __init__(self, workers: int = WORKER_THREADS):
        # The pool of worker threads (created once, reused for every job)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="grader")
        # attempt id -> list of Futures. Several threads touch this dictionary,
        # so every access is protected by the lock below.
        self._pending = {}
        self._lock = threading.Lock()

    # ----- Called from main.py (the web request thread) -----
    def submit(self, attempt_id, question_index: int, answer: str, source_text: str, question: str = "",
               exam_id=None, chunk_index: int = None):
        """Queue one grading job and return straight away."""
        if config.ON_VERCEL:        # no background work there: grade now (see config.py)
            self._grade_one(attempt_id, question_index, answer, source_text, question, exam_id, chunk_index)
            return
        future = self._pool.submit(self._grade_one, attempt_id, question_index, answer, source_text, question,
                                   exam_id, chunk_index)
        with self._lock:                                   # only one thread at a time here
            self._pending.setdefault(attempt_id, []).append(future)

    def wait_for(self, attempt_id, timeout: int = MAX_WAIT_SECONDS):
        """Block until every queued job of this attempt has finished."""
        with self._lock:
            futures = self._pending.pop(attempt_id, [])
        if futures:
            wait(futures, timeout=timeout)

    def pending_count(self, attempt_id) -> int:
        """How many jobs of this attempt are still running (used for testing)."""
        with self._lock:
            return sum(1 for f in self._pending.get(attempt_id, []) if not f.done())

    # ----- Runs INSIDE a worker thread -----
    def _grade_one(self, attempt_id, question_index: int, answer: str, source_text: str, question: str = "",
                   exam_id=None, chunk_index: int = None):
        # RAG: find other passages of the document that belong to this question
        related = vector_store.related(exam_id, question, skip_index=chunk_index) if exam_id and answer else []
        try:
            result = get_engine().grade_answer(answer, source_text, question, [r["text"] for r in related])
            fields = {
                "ai_score": result["score"],
                "final_score": result["score"],
                "verdict": result["verdict"],
                "reason": result["reason"],
                "graded_by": result.get("engine", ""),   # which engine graded (visible in Compass)
                "grading": "Done",
                # Shown on the result page. Only an AI engine reads them, not the keyword engine.
                "related": [] if result.get("engine", "").startswith("keyword") else related,
            }
        except Exception as error:
            # If grading crashes (for example the AI service is offline) the
            # exam must not break. Give 0 and let the examiner override it.
            print(f"[grader] Grading failed for attempt {attempt_id}: {error}")
            fields = {
                "ai_score": 0,
                "final_score": 0,
                "verdict": "Incorrect",
                "reason": "Automatic grading failed. The examiner can set the score manually.",
                "graded_by": "none",
                "grading": "Failed",
            }
        # Save the result. only_if_answer makes sure that we do not overwrite
        # the grade of a newer answer to the same question.
        attempt_repo.set_question_fields(attempt_id, question_index, fields, only_if_answer=answer)


# One shared service for the whole server (imported by main.py)
grading_service = GradingService()
