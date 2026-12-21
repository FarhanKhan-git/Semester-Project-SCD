"""
vivi_rag.py
Vivi as a RAG chatbot: understands the MEANING of a question.

    question
       |--> 1. greeting / thanks             -> fixed reply
       |--> 2. very similar to a saved FAQ   -> the fixed answer (instant)
       |--> 3. related to the project notes  -> Groq writes an answer using ONLY
       |                                        the closest notes
       '--> 4. nothing related               -> "I can only answer about VivaVoice"

If Groq or the embedding model is not available, Vivi uses the simple keyword
matching of FaqBot (chatbot_server.py), so she always answers.

The notes come from knowledge.md and the FAQs. Their vectors are saved in the
MongoDB collection "knowledge", so they are created only when a text changes.
SAFETY: exam documents are never searched here, so Vivi cannot leak an exam.
"""

import hashlib
import re
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path

import embeddings
from chatbot_server import MAX_QUESTION_CHARS, FaqBot
from vector_store import from_binary, to_binary

KNOWLEDGE_FILE = Path(__file__).resolve().parent / "knowledge.md"
SAME_QUESTION = 0.80         # this similar to a FAQ question = give its fixed answer
RELATED = 0.60               # below this the question is not about VivaVoice
PASSAGES = 4                 # how many notes Groq may read
AI_ANSWERS_PER_MINUTE = 12   # protects the free Groq limit (the exams need it too)
REMEMBERED_ANSWERS = 200


def load_knowledge(faqs: list, path: Path = KNOWLEDGE_FILE):
    """All notes as {"title", "text"}: the sections of knowledge.md + the FAQs."""
    notes = []
    for section in re.split(r"^# ", path.read_text(encoding="utf-8"), flags=re.M)[1:]:
        title, _, text = section.partition("\n")
        notes.append({"title": title.strip(), "text": text.strip()})
    return notes + [{"title": f["question"], "text": f["answer"]} for f in faqs]


def note_id(text: str) -> str:
    """Changes when the text or the embedding model changes."""
    return hashlib.sha256(f"{embeddings.MODEL_NAME}\n{text}".encode()).hexdigest()


def vectors_for(texts: list, repo) -> list:
    """The vector of every text. Saved vectors are reused from MongoDB."""
    ids = [note_id(t) for t in texts]
    saved = {n["_id"]: from_binary(n["embedding"]) for n in repo.list_all()}
    new = list(dict.fromkeys(t for i, t in zip(ids, texts) if i not in saved))
    if new:
        for text, vector in zip(new, embeddings.get_embedder().embed(new)):
            saved[note_id(text)] = vector
    repo.sync([{"_id": note_id(t), "text": t, "embedding": to_binary(saved[note_id(t)]),
                "embedding_model": embeddings.MODEL_NAME} for t in new], ids)
    return [saved[i] for i in ids]


class RagBot(FaqBot):
    """FaqBot + search by meaning + answers written by the language model."""

    def __init__(self, faqs: list, repo, engine):
        super().__init__(faqs)
        import numpy
        self.engine = engine                      # writes answers (its own Groq connection)
        self.notes = load_knowledge(faqs)
        questions = [f["question"] for f in faqs]
        vectors = vectors_for(questions + [f"{n['title']}\n{n['text']}" for n in self.notes], repo)
        self.question_matrix = numpy.stack(vectors[:len(faqs)])
        self.note_matrix = numpy.stack(vectors[len(faqs):])
        self._answers = OrderedDict()             # question -> answer already written by Groq
        self._calls = deque()                     # times of the last Groq calls
        self._lock = threading.Lock()

    def find_answer(self, question: str) -> dict:
        question = " ".join((question or "").split())[:MAX_QUESTION_CHARS]
        if self.small_talk(question):
            return super().find_answer(question)
        try:
            vector = embeddings.embed_query(question)
        except Exception as error:
            print(f"[vivi] Search by meaning is not available ({error}).")
            return super().find_answer(question)

        # 2. The same question as a saved FAQ?
        faq_scores = self.question_matrix @ vector
        best = int(faq_scores.argmax())
        near = [self.faqs[i]["question"] for i in faq_scores.argsort()[::-1][:4]]
        if faq_scores[best] >= SAME_QUESTION:
            faq = self.faqs[best]
            return {"answer": faq["answer"], "question": faq["question"], "suggestions": near[1:]}

        # 3. Something the project notes can answer?
        note_scores = self.note_matrix @ vector
        order = note_scores.argsort()[::-1][:PASSAGES]
        if note_scores[order[0]] >= RELATED:
            answer = self._written_answer(question, [self.notes[i] for i in order])
            if answer is None:                    # Groq is off or busy: best keyword match
                return super().find_answer(question)
            if answer:
                return {"answer": answer, "question": None, "suggestions": near[:3]}

        # 4. Not about VivaVoice
        return {"answer": "Sorry, I can only answer questions about VivaVoice. Try one of these:",
                "question": None, "suggestions": near[:3]}

    def _written_answer(self, question: str, notes: list):
        """Groq's answer, "" if the notes do not contain it, None if Groq cannot help now."""
        key = question.lower().rstrip("?!. ")
        with self._lock:
            if key in self._answers:
                self._answers.move_to_end(key)
                return self._answers[key]
            now = time.monotonic()
            while self._calls and now - self._calls[0] > 60:
                self._calls.popleft()
            if len(self._calls) >= AI_ANSWERS_PER_MINUTE:
                return None
            self._calls.append(now)
        answer = self.engine.answer_question(question, [f"{n['title']}: {n['text']}" for n in notes])
        if answer is not None:
            with self._lock:
                self._answers[key] = answer
                if len(self._answers) > REMEMBERED_ANSWERS:
                    self._answers.popitem(last=False)
        return answer
