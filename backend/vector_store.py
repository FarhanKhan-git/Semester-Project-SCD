"""
vector_store.py
Step 3 of RAG: the local VECTOR DATABASE, built on MongoDB.

WHERE THE VECTORS LIVE
----------------------
Every chunk in the "chunks" collection also stores its vector:

    { exam_id, index, text, embedding: <384 numbers, binary>, embedding_model }

So one MongoDB holds the text AND the vectors, and deleting an exam deletes
its vectors too.

HOW THE SEARCH WORKS
--------------------
MongoDB's own $vectorSearch needs an extra program (mongot) that does not
exist for Windows, so the search is done here:
    1. The vectors of one exam are read from MongoDB once and kept in memory
       as a matrix (one row per chunk).
    2. The question is turned into a vector.
    3. matrix @ question gives the similarity (cosine) of ALL chunks at once.
    4. The rows with the highest similarity are the answer.
This checks every chunk (exact search, nothing is missed).

THREADS: one background worker creates vectors, so a big document never blocks
the website. If the model is missing, the exam works without vector search.
"""

import random
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import embeddings
from bson.binary import Binary, BinaryVectorDtype
from repositories import chunk_repo

CACHED_EXAMS = 30        # how many exams keep their vectors in memory
SAVE_EVERY = 64          # chunks per step (progress is saved after each step)
RELATED_CHUNKS = 2       # extra passages given to the grader
MIN_SIMILARITY = 0.65    # passages below this are not related enough


def to_binary(vector) -> Binary:
    """384 numbers -> MongoDB's compact vector format (4 bytes per number)."""
    return Binary.from_vector([float(x) for x in vector], BinaryVectorDtype.FLOAT32)


def from_binary(data):
    """The opposite of to_binary. The first 2 bytes are MongoDB's header."""
    import numpy
    return numpy.frombuffer(bytes(data), dtype="<f4", offset=2)


class VectorStore:

    def __init__(self, repo=chunk_repo):
        self.repo = repo
        self._cache = OrderedDict()       # exam id -> (list of chunks, matrix)
        self._lock = threading.Lock()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="embed")

    # ----- Creating vectors -----
    def index_exam(self, exam_id) -> int:
        """Create the missing vectors of one exam. Returns how many were made."""
        missing = self.repo.list_without_vector(exam_id, embeddings.MODEL_NAME)
        for start in range(0, len(missing), SAVE_EVERY):
            part = missing[start:start + SAVE_EVERY]
            vectors = embeddings.get_embedder().embed([c["text"] for c in part])
            self.repo.save_vectors([(c["_id"], to_binary(v)) for c, v in zip(part, vectors)],
                                   embeddings.MODEL_NAME)
        self.forget(exam_id)
        return len(missing)

    def index_in_background(self, exam_id):
        """Same, in the worker thread. Returns a Future."""
        return self._worker.submit(self._index_safely, exam_id)

    def _index_safely(self, exam_id):
        try:
            self.index_exam(exam_id)
        except Exception as error:
            print(f"[vectors] Exam {exam_id} has no vectors yet ({error}). It still works without them.")

    def index_old_exams(self):
        """Give vectors to the chunks that were saved before this feature existed."""
        for exam_id in self.repo.exams_without_vectors(embeddings.MODEL_NAME):
            self.index_in_background(exam_id)

    # ----- Reading vectors -----
    def _load(self, exam_id):
        """(chunks, matrix) of one exam from memory or MongoDB, or None."""
        with self._lock:
            if exam_id in self._cache:
                self._cache.move_to_end(exam_id)
                return self._cache[exam_id]
        chunks = self.repo.list_with_vectors(exam_id)
        if not chunks or any(c.get("embedding_model") != embeddings.MODEL_NAME for c in chunks):
            return None                    # not ready yet
        import numpy
        matrix = numpy.stack([from_binary(c.pop("embedding")) for c in chunks])
        with self._lock:
            self._cache[exam_id] = (chunks, matrix)
            while len(self._cache) > CACHED_EXAMS:
                self._cache.popitem(last=False)     # forget the oldest one
        return chunks, matrix

    def forget(self, exam_id):
        """Remove an exam from memory (it was deleted or changed)."""
        with self._lock:
            self._cache.pop(exam_id, None)

    # ----- Searching -----
    def search(self, exam_id, text: str, limit: int = RELATED_CHUNKS, skip_index=None,
               min_similarity: float = MIN_SIMILARITY):
        """The chunks of this exam that are closest in meaning to `text`, best first."""
        loaded = self._load(exam_id)
        if loaded is None or not text.strip():
            return []
        chunks, matrix = loaded
        scores = matrix @ embeddings.embed_query(text)
        found = []
        for row in scores.argsort()[::-1]:
            if len(found) == limit or scores[row] < min_similarity:
                break
            if chunks[row]["index"] != skip_index:
                found.append({"index": chunks[row]["index"], "text": chunks[row]["text"],
                              "similarity": round(float(scores[row]), 3)})
        return found

    def related(self, exam_id, text: str, skip_index=None):
        """search() for the grader: returns [] instead of an error."""
        try:
            return self.search(exam_id, text, skip_index=skip_index)
        except Exception as error:
            print(f"[vectors] Search is not available ({error}).")
            return []

    def pick_different(self, exam_id, chunks: list, count: int):
        """Choose `count` random chunks about DIFFERENT topics. For each question
        a few random chunks are compared and the one least similar to the chunks
        already chosen wins. Without vectors it is a plain random choice."""
        count = min(count, len(chunks))
        try:
            loaded = self._load(exam_id)
        except Exception:
            loaded = None
        if loaded is None or count < 2:
            return random.sample(chunks, count)
        stored, matrix = loaded
        row_of = {c["index"]: row for row, c in enumerate(stored)}
        left = [c for c in chunks if c["index"] in row_of]
        if len(left) < count:
            return random.sample(chunks, count)
        random.shuffle(left)
        picked = [left.pop()]
        while len(picked) < count:
            candidates = random.sample(left, min(4, len(left)))
            chosen_rows = matrix[[row_of[c["index"]] for c in picked]]
            best = min(candidates, key=lambda c: float((chosen_rows @ matrix[row_of[c["index"]]]).max()))
            left.remove(best)
            picked.append(best)
        return picked


# One shared store for the whole server
vector_store = VectorStore()
