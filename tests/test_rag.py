"""Tests for the RAG parts: embeddings.py, vector_store.py, vivi_rag.py and the
Groq prompts of ai_engine.py. The embedding model, MongoDB and Groq are all
replaced with small fakes, so nothing is downloaded and no internet is used."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import hashlib
import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import embeddings
import vivi_rag
from ai_engine import GroqEngine, KeywordEngine
from chatbot_server import load_faq_file, update_old_answers
from grader import GradingService
from vector_store import VectorStore, from_binary, to_binary


class FakeEmbedder:
    """Texts that share words get similar vectors (no AI model needed)."""

    def __init__(self):
        self.embedded = []

    def embed(self, texts):
        self.embedded += texts
        rows = np.zeros((len(texts), embeddings.DIMENSIONS), dtype=np.float32)
        for row, text in zip(rows, texts):
            for word in text.lower().replace("?", "").replace(".", "").split():
                row[int(hashlib.md5(word.encode()).hexdigest(), 16) % embeddings.DIMENSIONS] += 1
            row /= np.linalg.norm(row) or 1
        return rows


class FakeChunkRepo:
    """Keeps the chunks in a list instead of MongoDB."""

    def __init__(self, texts):
        self.chunks = [{"_id": i, "exam_id": "exam", "index": i, "text": t} for i, t in enumerate(texts)]
        self.reads = 0

    def list_without_vector(self, exam_id, model):
        return [dict(c) for c in self.chunks if c.get("embedding_model") != model]

    def exams_without_vectors(self, model):
        return ["exam"] if self.list_without_vector("exam", model) else []

    def save_vectors(self, vectors, model):
        for chunk_id, vector in vectors:
            self.chunks[chunk_id].update(embedding=vector, embedding_model=model)

    def list_with_vectors(self, exam_id):
        self.reads += 1
        return [dict(c) for c in self.chunks]


class RagTestCase(unittest.TestCase):
    """Replaces the real embedding model with the fake one in every test."""

    def setUp(self):
        self.embedder = FakeEmbedder()
        embeddings.embed_query.cache_clear()
        self.addCleanup(embeddings.embed_query.cache_clear)
        patcher = patch.object(embeddings, "get_embedder", return_value=self.embedder)
        self.get_embedder = patcher.start()
        self.addCleanup(patcher.stop)


class EmbeddingsTest(RagTestCase):

    def test_same_question_is_embedded_only_once(self):
        embeddings.embed_query("what is testing")
        embeddings.embed_query("what is testing")
        self.assertEqual(self.embedder.embedded, ["what is testing"])

    def test_damaged_download_is_deleted_and_reported(self):
        with tempfile.TemporaryDirectory() as folder, tests.quiet(), \
                patch.object(embeddings, "MODEL_FOLDER", Path(folder)), \
                patch("embeddings.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.side_effect = [b"not the model", b""]
            with self.assertRaises(RuntimeError):
                embeddings.download_model()
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_model_is_not_downloaded_twice(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(embeddings, "MODEL_FOLDER", Path(folder)), \
                patch("embeddings.urllib.request.urlopen") as urlopen:
            for name in embeddings.MODEL_FILES:
                (Path(folder) / name).write_text("x")
            embeddings.download_model()
            urlopen.assert_not_called()


class VectorFormatTest(unittest.TestCase):

    def test_vector_survives_saving_and_loading(self):
        vector = np.random.default_rng(1).random(384, dtype=np.float32)
        np.testing.assert_array_equal(from_binary(to_binary(vector)), vector)

    def test_vector_is_compact(self):
        self.assertEqual(len(to_binary(np.zeros(384))), 384 * 4 + 2)


class VectorStoreTest(RagTestCase):

    TEXTS = ["branch coverage counts executed branches", "regression testing repeats old tests",
             "coverage of statements and branches", "a test plan lists the schedule"]

    def setUp(self):
        super().setUp()
        self.repo = FakeChunkRepo(self.TEXTS)
        self.store = VectorStore(self.repo)

    def test_indexing_creates_a_vector_for_every_chunk(self):
        self.assertEqual(self.store.index_exam("exam"), 4)
        self.assertTrue(all("embedding" in c for c in self.repo.chunks))

    def test_indexing_again_does_no_extra_work(self):
        self.store.index_exam("exam")
        self.assertEqual(self.store.index_exam("exam"), 0)
        self.assertEqual(len(self.embedder.embedded), 4)

    def test_old_exams_get_vectors_in_the_background(self):
        self.store.index_old_exams()
        self.store._worker.shutdown(wait=True)
        self.assertEqual(self.repo.list_without_vector("exam", embeddings.MODEL_NAME), [])

    def test_search_returns_closest_chunks_first(self):
        self.store.index_exam("exam")
        found = self.store.search("exam", "regression testing", min_similarity=0.1)
        self.assertEqual(found[0]["index"], 1)
        self.assertGreater(found[0]["similarity"], 0.5)

    def test_search_skips_the_source_chunk(self):
        self.store.index_exam("exam")
        found = self.store.search("exam", "branch coverage", skip_index=0, min_similarity=0.1)
        self.assertNotIn(0, [f["index"] for f in found])

    def test_search_leaves_out_unrelated_chunks(self):
        self.store.index_exam("exam")
        self.assertEqual(self.store.search("exam", "biryani recipe"), [])

    def test_search_before_vectors_exist_returns_nothing(self):
        self.assertEqual(self.store.search("exam", "branch coverage"), [])

    def test_vectors_are_read_from_mongodb_only_once(self):
        self.store.index_exam("exam")
        self.store.search("exam", "coverage")
        self.store.search("exam", "testing")
        self.assertEqual(self.repo.reads, 1)

    def test_deleted_exam_is_forgotten(self):
        self.store.index_exam("exam")
        self.store.search("exam", "coverage")
        self.repo.chunks = []
        self.store.forget("exam")
        self.assertEqual(self.store.search("exam", "coverage"), [])

    def test_memory_keeps_a_limited_number_of_exams(self):
        self.store.index_exam("exam")
        with patch("vector_store.CACHED_EXAMS", 2):
            for exam_id in ("a", "b", "c"):
                self.store.search(exam_id, "coverage")
        self.assertEqual(list(self.store._cache), ["b", "c"])

    def test_missing_model_never_breaks_grading(self):
        self.store.index_exam("exam")
        self.get_embedder.side_effect = RuntimeError("no model")
        with tests.quiet():
            self.assertEqual(self.store.related("exam", "branch coverage"), [])

    def test_missing_model_never_breaks_an_upload(self):
        self.get_embedder.side_effect = RuntimeError("no model")
        with tests.quiet():
            self.store.index_in_background("exam").result(timeout=5)   # no error

    def test_picked_chunks_are_about_different_topics(self):
        # 3 copies of one topic + 1 other: two questions must cover both topics
        repo = FakeChunkRepo(["branch coverage"] * 3 + ["regression tests"])
        store = VectorStore(repo)
        store.index_exam("exam")
        for _ in range(20):
            picked = store.pick_different("exam", repo.chunks, 2)
            self.assertEqual({c["text"] for c in picked}, {"branch coverage", "regression tests"})

    def test_picking_gives_the_right_number_without_repeats(self):
        for ready in (False, True):          # without vectors, then with vectors
            if ready:
                self.store.index_exam("exam")
            for count, expected in ((1, 1), (3, 3), (4, 4), (9, 4)):
                with self.subTest(ready=ready, count=count):
                    picked = self.store.pick_different("exam", self.repo.chunks, count)
                    self.assertEqual(len({c["index"] for c in picked}), expected)


class GraderUsesRagTest(unittest.TestCase):

    def grade(self, engine_name):
        engine = MagicMock()
        engine.grade_answer.return_value = {"score": 8, "verdict": "Correct", "reason": "", "engine": engine_name}
        related = [{"index": 4, "text": "more text", "similarity": 0.8}]
        with patch("grader.get_engine", return_value=engine), patch("grader.attempt_repo") as repo, \
                patch("grader.vector_store") as store:
            store.related.return_value = related
            GradingService(1)._grade_one("attempt", 0, "my answer", "source", "question?", "exam", 2)
            store.related.assert_called_once_with("exam", "question?", skip_index=2)
            return engine, repo.set_question_fields.call_args[0][2]

    def test_related_passages_reach_the_ai_and_are_saved(self):
        engine, saved = self.grade("groq")
        engine.grade_answer.assert_called_once_with("my answer", "source", "question?", ["more text"])
        self.assertEqual(saved["related"][0]["index"], 4)

    def test_passages_are_not_shown_when_the_keyword_engine_graded(self):
        self.assertEqual(self.grade("keyword (fallback)")[1]["related"], [])


class GroqEngineTest(unittest.TestCase):

    def setUp(self):
        self.engine = GroqEngine()
        self.engine._ask = MagicMock()

    def test_all_questions_are_written_in_one_request(self):
        self.engine._ask.return_value = json.dumps({"1": "What is branch coverage?", "2": "What is a test plan?"})
        self.assertEqual(self.engine.generate_questions(["one", "two"], "Easy"),
                         ["What is branch coverage?", "What is a test plan?"])
        self.assertEqual(self.engine._ask.call_count, 1)

    def test_a_missing_question_is_asked_for_separately(self):
        self.engine._ask.side_effect = ['{"1": "What is branch coverage?"}', "What is a test plan about?"]
        self.assertEqual(self.engine.generate_questions(["one", "two"], "Easy")[1], "What is a test plan about?")

    def test_repeated_questions_are_replaced(self):
        same = "What is branch coverage?"
        self.engine._ask.side_effect = [json.dumps({"1": same, "2": same}), "What is a test plan about?"]
        self.assertEqual(len(set(self.engine.generate_questions(["one", "two"], "Easy"))), 2)

    def test_reply_that_is_not_json_still_gives_questions(self):
        self.engine._ask.side_effect = ["Sorry!", "What is branch coverage?", "What is a test plan?"]
        self.assertEqual(len(self.engine.generate_questions(["one", "two"], "Easy")), 2)

    def test_keyword_engine_writes_the_questions_when_groq_is_down(self):
        self.engine._ask.side_effect = RuntimeError("offline")
        with tests.quiet():
            questions = self.engine.generate_questions(["Unit testing checks units. Unit testing is fast."] * 2, "Easy")
        self.assertEqual(len(questions), 2)
        self.assertEqual(self.engine._ask.call_count, 1)      # does not try again for every question

    def test_grading_prompt_contains_source_and_related_passages(self):
        self.engine._ask.return_value = '{"score": 9, "reason": "Good."}'
        self.engine.grade_answer("answer", "SOURCE-TEXT", "question", ["EXTRA-TEXT"])
        prompt = self.engine._ask.call_args[0][1]
        self.assertIn("SOURCE-TEXT", prompt)
        self.assertIn("EXTRA-TEXT", prompt)

    def test_answer_not_in_the_notes_is_empty(self):
        self.engine._ask.return_value = "NOT_FOUND"
        self.assertEqual(self.engine.answer_question("q", ["note"]), "")

    def test_answer_is_none_when_groq_is_down(self):
        self.engine._ask.side_effect = RuntimeError("offline")
        with tests.quiet():
            self.assertIsNone(self.engine.answer_question("q", ["note"]))


class ViviRagTest(RagTestCase):

    def setUp(self):
        super().setUp()
        self.repo = MagicMock()
        self.repo.list_all.return_value = []
        self.engine = MagicMock()
        self.engine.answer_question.return_value = "Written by Groq."
        self.faqs = load_faq_file()
        self.bot = vivi_rag.RagBot(self.faqs, self.repo, self.engine)
        # The fake vectors are less similar than real ones, so use a lower limit
        patcher = patch.object(vivi_rag, "RELATED", 0.2)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_faq_question_gets_the_fixed_answer_without_groq(self):
        for faq in self.faqs:
            with self.subTest(question=faq["question"]):
                self.assertEqual(self.bot.find_answer(faq["question"])["answer"], faq["answer"])
        self.engine.answer_question.assert_not_called()

    def test_greeting_does_not_use_groq(self):
        self.assertIn("Vivi", self.bot.find_answer("hello")["answer"])
        self.engine.answer_question.assert_not_called()

    def test_other_project_question_is_written_by_groq_from_the_notes(self):
        reply = self.bot.find_answer("where are the vectors stored in the local MongoDB")
        self.assertEqual(reply["answer"], "Written by Groq.")
        passages = self.engine.answer_question.call_args[0][1]
        self.assertTrue(any(p.startswith("Vector database") for p in passages))
        self.assertEqual(len(passages), vivi_rag.PASSAGES)

    def test_unrelated_question_is_refused_without_groq(self):
        self.assertIn("only answer questions about VivaVoice", self.bot.find_answer("biryani recipe")["answer"])
        self.engine.answer_question.assert_not_called()

    def test_refuses_when_the_notes_do_not_contain_the_answer(self):
        self.engine.answer_question.return_value = ""
        self.assertIn("only answer questions", self.bot.find_answer("where are the vectors stored in it")["answer"])

    def test_same_question_uses_groq_once(self):
        for text in ("where are the vectors stored", "Where are the vectors stored?"):
            self.bot.find_answer(text)
        self.assertEqual(self.engine.answer_question.call_count, 1)

    def test_groq_calls_per_minute_are_limited(self):
        for i in range(vivi_rag.AI_ANSWERS_PER_MINUTE + 5):
            self.bot.find_answer(f"where are the vectors stored {i}")
        self.assertEqual(self.engine.answer_question.call_count, vivi_rag.AI_ANSWERS_PER_MINUTE)

    def test_keyword_matching_answers_when_groq_is_down(self):
        self.engine.answer_question.return_value = None
        reply = self.bot.find_answer("please explain practice mode for my own report")
        self.assertEqual(reply["question"], "What is Practice Mode?")

    def test_keyword_matching_answers_when_the_model_is_missing(self):
        self.get_embedder.side_effect = RuntimeError("no model")
        with tests.quiet():
            self.assertEqual(self.bot.find_answer("reset my password")["question"],
                             "I forgot my password. What do I do?")

    def test_saved_vectors_are_reused(self):
        saved = self.repo.sync.call_args[0][0]
        self.repo.list_all.return_value = saved
        self.embedder.embedded.clear()
        vivi_rag.RagBot(self.faqs, self.repo, self.engine)
        self.assertEqual(self.embedder.embedded, [])

    def test_notes_contain_no_secrets(self):
        text = " ".join(n["text"] for n in self.bot.notes)
        for secret in ("Admin@123", "gsk_", "admin@vivavoice.local"):
            self.assertNotIn(secret, text)

    def test_keyword_engine_has_no_free_answers(self):
        self.assertIsNone(KeywordEngine().answer_question("q", ["note"]))


class UpdateFaqTest(unittest.TestCase):

    def test_only_rewritten_answers_are_updated(self):
        repo = MagicMock()
        update_old_answers(repo)
        changed = [c[0][0] for c in repo.replace_answer.call_args_list]
        self.assertEqual(changed, [f["question"] for f in load_faq_file() if "old_answer" in f])
        self.assertIn("How does this chatbot work?", changed)


if __name__ == "__main__":
    unittest.main()
