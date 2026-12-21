"""
ingestion.py
THREADS (part 2 of 2): processing an uploaded document in the background.

THE PROBLEM
-----------
Reading a big PDF, splitting it into chunks and saving them can take several
seconds. The examiner should not wait on a frozen page.

THE SOLUTION
------------
When the examiner clicks "Create Exam":
    1. The server saves the exam with status "Processing" and replies at once.
    2. It starts a separate Thread (start_in_background) that does the slow work.
    3. The thread reads the file, creates the chunks and their vectors, stores them
       in MongoDB and finally changes the exam status to "Active" (or "Failed" with the reason).
    4. Meanwhile the web page asks the server every 2 seconds
       "are you done yet?" (polling) and shows the result when ready.

Exam status life-cycle:   Processing  ->  Active  ->  Closed
                                      \\->  Failed
"""

import threading
import traceback
from concurrent.futures import wait

import config
import documents
from repositories import chunk_repo, exam_repo
from vector_store import vector_store

# The exam opens as soon as the vectors are ready, or after this many seconds
# (a very big document finishes its vectors in the background).
MAX_VECTOR_WAIT_SECONDS = 200 if config.ON_VERCEL else 8
MIN_CHUNKS = 3   # a document must give at least this many chunks (about 360 words)


def process_document(exam_id, file_name: str, file_bytes: bytes, requested_questions: int):
    """The slow work. It runs inside a background thread (or directly for
    Practice Mode, which has to wait for the chunks anyway)."""
    try:
        # Step 1: read the text out of the PDF / DOCX / TXT file
        text = documents.extract_text(file_name, file_bytes)

        # Step 2: split the text into chunks of about 120 words
        pieces = documents.split_into_chunks(text)
        if len(pieces) < MIN_CHUNKS:
            raise ValueError(
                f"The document is too short ({len(pieces)} section(s) found, "
                f"at least {MIN_CHUNKS} needed). Please upload a document with more text.")

        # The exam may have been deleted while we were working. Then stop.
        if exam_repo.find_by_id(exam_id) is None:
            return

        # Step 3: store the chunks, then create their vectors (vector_store.py)
        chunk_repo.insert_for_exam(exam_id, pieces)
        wait([vector_store.index_in_background(exam_id)], timeout=MAX_VECTOR_WAIT_SECONDS)

        # Step 4: mark the exam ready
        exam_repo.update(exam_id, {
            "status": "Active",
            "num_questions": min(requested_questions, len(pieces)),
            "word_count": len(text.split()),
            "chunk_count": len(pieces),
        })

    except ValueError as error:
        # Problems we expect (wrong file type, document too short): show the message
        exam_repo.update(exam_id, {"status": "Failed", "error": str(error)})
    except Exception:
        # Anything else (for example a damaged PDF): log it, show a friendly message
        traceback.print_exc()
        exam_repo.update(exam_id, {
            "status": "Failed",
            "error": "This file could not be read. Please upload a valid PDF, DOCX or TXT file."})


def start_in_background(exam_id, file_name: str, file_bytes: bytes, requested_questions: int):
    """Start the slow work in its own thread and return immediately."""
    if config.ON_VERCEL:            # no background work there: do it now (see config.py)
        return process_document(exam_id, file_name, file_bytes, requested_questions)
    thread = threading.Thread(
        target=process_document,
        args=(exam_id, file_name, file_bytes, requested_questions),
        name=f"ingest-{exam_id}",
        daemon=True,   # daemon: the thread will not stop the server from shutting down
    )
    thread.start()
    return thread
