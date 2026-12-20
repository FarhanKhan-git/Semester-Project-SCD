"""Tests for backend/ai_engine.py: keyword helpers, the KeywordEngine (Strategy)
and the AIEngineFactory (Factory). Groq is never called."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import os
import unittest
from unittest.mock import patch

import ai_engine
from ai_engine import AIEngine, AIEngineFactory, KeywordEngine

CHUNK = ("Black box testing checks the software without looking at the code. "
         "Black box testing uses requirements to design test cases. "
         "White box testing looks inside the code and measures branch coverage. "
         "Branch coverage shows how many branches of the code were executed by the tests. "
         "Testers combine black box testing and white box testing to find more defects.")


class WordHelpersTest(unittest.TestCase):

    def test_stem_removes_common_endings(self):
        self.assertEqual(ai_engine.stem("testing"), "test")
        self.assertEqual(ai_engine.stem("tested"), "test")
        self.assertEqual(ai_engine.stem("tests"), "test")

    def test_stem_keeps_short_words(self):
        self.assertEqual(ai_engine.stem("bus"), "bus")

    def test_words_of_removes_stop_words_and_lowercases(self):
        self.assertEqual(ai_engine.words_of("The Software IS tested"), ["software", "tested"])

    def test_keywords_returns_most_frequent_stems(self):
        found = ai_engine.keywords(CHUNK, 3)
        self.assertEqual(len(found), 3)
        self.assertIn("test", found)

    def test_topics_prefers_repeated_two_word_phrases(self):
        found = ai_engine.topics(CHUNK)
        self.assertEqual(len(found[0].split()), 2)     # a two-word phrase comes first
        self.assertIn("black box", found)
        self.assertIn("branch coverage", found)


class VerdictTest(unittest.TestCase):

    def test_verdict_boundaries(self):
        self.assertEqual(ai_engine.verdict_for(10), "Correct")
        self.assertEqual(ai_engine.verdict_for(7), "Correct")
        self.assertEqual(ai_engine.verdict_for(6), "Partially Correct")
        self.assertEqual(ai_engine.verdict_for(4), "Partially Correct")
        self.assertEqual(ai_engine.verdict_for(3), "Incorrect")
        self.assertEqual(ai_engine.verdict_for(0), "Incorrect")


class KeywordEngineTest(unittest.TestCase):

    def setUp(self):
        self.engine = KeywordEngine()

    def test_easy_question_wording(self):
        question = self.engine.generate_question(CHUNK, "Easy")
        self.assertTrue(question.startswith("According to the document, what is"))

    def test_medium_question_wording(self):
        self.assertTrue(self.engine.generate_question(CHUNK, "Medium").startswith("Explain"))

    def test_hard_question_compares_two_topics(self):
        self.assertTrue(self.engine.generate_question(CHUNK, "Hard").startswith("Compare"))

    def test_question_avoids_topics_already_asked(self):
        first = self.engine.generate_question(CHUNK, "Easy")
        second = self.engine.generate_question(CHUNK, "Easy", avoid=[first])
        self.assertNotEqual(first, second)

    def test_empty_answer_scores_zero(self):
        result = self.engine.grade_answer("   ", CHUNK)
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["verdict"], "Incorrect")

    def test_good_answer_scores_high(self):
        answer = ("Black box testing checks software using requirements, white box testing "
                  "looks at the code and measures branch coverage of the tests.")
        result = self.engine.grade_answer(answer, CHUNK)
        self.assertGreaterEqual(result["score"], 7)
        self.assertEqual(result["verdict"], "Correct")

    def test_unrelated_answer_scores_low(self):
        result = self.engine.grade_answer("I like cricket and biryani on weekends.", CHUNK)
        self.assertLess(result["score"], 4)

    def test_result_has_all_fields_and_valid_range(self):
        result = self.engine.grade_answer("testing code", CHUNK)
        self.assertEqual(set(result), {"score", "verdict", "reason", "engine"})
        self.assertTrue(0 <= result["score"] <= 10)
        self.assertEqual(result["engine"], "keyword")


class FactoryTest(unittest.TestCase):

    def test_keyword_name_builds_keyword_engine(self):
        self.assertIsInstance(AIEngineFactory.create("keyword"), KeywordEngine)

    def test_unknown_name_falls_back_to_keyword(self):
        with tests.quiet():
            self.assertIsInstance(AIEngineFactory.create("does-not-exist"), KeywordEngine)

    def test_groq_without_real_key_falls_back_to_keyword(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "paste_your_key_here"}), tests.quiet():
            self.assertIsInstance(AIEngineFactory.create("groq"), KeywordEngine)

    def test_auto_without_key_uses_keyword(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            self.assertIsInstance(AIEngineFactory.create("auto"), KeywordEngine)

    def test_every_engine_follows_the_blueprint(self):
        self.assertIsInstance(AIEngineFactory.create("keyword"), AIEngine)

    def test_blueprint_cannot_be_created_directly(self):
        with self.assertRaises(TypeError):
            AIEngine()


if __name__ == "__main__":
    unittest.main()
