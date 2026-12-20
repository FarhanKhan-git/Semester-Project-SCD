"""Tests for the "Ask Vivi" chatbot: FAQ matching (chatbot_server.FaqBot),
saving FAQs in MongoDB (seed_faqs), and REAL socket communication between
chatbot_client.py and chatbot_server.py, plus the /ws/chat WebSocket route."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import json
import socket
import threading
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import chatbot_client
import chatbot_server
import main
from chatbot_server import ChatbotServer, FaqBot

FAQS = chatbot_server.load_faq_file()


def free_port() -> int:
    """A port number that nothing is listening on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FaqFileTest(unittest.TestCase):

    def test_every_faq_has_question_keywords_and_answer(self):
        self.assertGreaterEqual(len(FAQS), 10)
        for faq in FAQS:
            with self.subTest(faq=faq.get("question")):
                self.assertTrue(faq["question"].strip())
                self.assertTrue(faq["answer"].strip())
                self.assertIsInstance(faq["keywords"], list)
                self.assertTrue(faq["keywords"])

    def test_questions_are_unique(self):
        questions = [f["question"] for f in FAQS]
        self.assertEqual(len(questions), len(set(questions)))


class FaqBotTest(unittest.TestCase):

    def setUp(self):
        self.bot = FaqBot(FAQS)

    def test_every_faq_question_finds_its_own_answer(self):
        for faq in FAQS:
            with self.subTest(question=faq["question"]):
                self.assertEqual(self.bot.find_answer(faq["question"])["answer"], faq["answer"])

    def test_questions_in_own_words(self):
        examples = {
            "how do i reset my password": "I forgot my password. What do I do?",
            "can I upload a pdf file?": "Which files can I upload?",
            "how is my answer graded": "How are answers graded?",
            "where do I enter the exam code": "How does a student join an exam?",
            "what is practice mode": "What is Practice Mode?",
            "my mic is not working": "How does the voice exam work?",
            "which design patterns did you use": "Which design patterns are used?",
            "WHAT IS VIVAVOICE": "What is VivaVoice?",
        }
        for question, expected in examples.items():
            with self.subTest(question=question):
                self.assertEqual(self.bot.find_answer(question)["question"], expected)

    def test_greeting_gets_welcome_and_suggestions(self):
        reply = self.bot.find_answer("Hello!")
        self.assertIn("Vivi", reply["answer"])
        self.assertIsNone(reply["question"])
        self.assertEqual(len(reply["suggestions"]), 3)

    def test_empty_message_gets_welcome(self):
        self.assertIn("Vivi", self.bot.find_answer("   ")["answer"])

    def test_thanks_gets_polite_reply(self):
        self.assertIn("welcome", self.bot.find_answer("thank you")["answer"].lower())

    def test_unrelated_question_is_politely_refused(self):
        reply = self.bot.find_answer("who won the cricket world cup")
        self.assertIn("only answer questions about VivaVoice", reply["answer"])
        self.assertIsNone(reply["question"])
        self.assertTrue(reply["suggestions"])

    def test_suggestions_do_not_repeat_the_answered_question(self):
        reply = self.bot.find_answer("What is Practice Mode?")
        self.assertNotIn("What is Practice Mode?", reply["suggestions"])

    def test_very_long_question_does_not_crash(self):
        reply = self.bot.find_answer("password " * 1000)
        self.assertEqual(reply["question"], "What are the password rules?")

    def test_works_with_an_empty_faq_list(self):
        reply = FaqBot([]).find_answer("what is vivavoice")
        self.assertIn("only answer questions", reply["answer"])


class SeedFaqsTest(unittest.TestCase):

    def test_empty_collection_is_filled_from_json(self):
        repo = MagicMock()
        repo.count.return_value = 0
        added = chatbot_server.seed_faqs(repo)

        self.assertEqual(added, len(FAQS))
        saved = repo.insert_many.call_args[0][0]
        self.assertEqual([f["order"] for f in saved], list(range(len(FAQS))))
        self.assertEqual(saved[0]["question"], FAQS[0]["question"])

    def test_existing_faqs_are_never_overwritten(self):
        repo = MagicMock()
        repo.count.return_value = 5
        self.assertEqual(chatbot_server.seed_faqs(repo), 0)
        repo.insert_many.assert_not_called()

    def test_falls_back_to_json_when_mongodb_is_down(self):
        with patch("repositories.faq_repo") as repo:
            repo.list_all.side_effect = Exception("MongoDB is not running")
            with tests.quiet():
                self.assertEqual(chatbot_server.load_faqs_from_database(), FAQS)

    def test_loads_faqs_from_mongodb(self):
        from_db = [{"question": "From DB?", "keywords": ["db"], "answer": "Yes."}]
        with patch("repositories.faq_repo") as repo:
            repo.list_all.return_value = from_db
            self.assertEqual(chatbot_server.load_faqs_from_database(), from_db)


class SocketClientServerTest(unittest.TestCase):
    """Starts a REAL socket server on a free port and talks to it."""

    @classmethod
    def setUpClass(cls):
        cls.server = ChatbotServer(FaqBot(FAQS), host="127.0.0.1", port=0)   # 0 = any free port
        with tests.quiet():
            assert cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def ask(self, question):
        return chatbot_client.ask(question, host="127.0.0.1", port=self.server.port)

    def test_client_gets_answer_from_server(self):
        reply = self.ask("What is Practice Mode?")
        self.assertEqual(reply["question"], "What is Practice Mode?")
        self.assertIn("answer", reply)
        self.assertIn("suggestions", reply)

    def test_one_connection_can_ask_many_questions(self):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as conn:
            reader = conn.makefile("r", encoding="utf-8")
            for question in ("hello", "What are the password rules?"):
                conn.sendall((question + "\n").encode("utf-8"))
                self.assertIn("answer", json.loads(reader.readline()))

    def test_many_clients_at_the_same_time(self):
        # Each client is served by its own thread on the server
        results, errors = [], []

        def one_client():
            try:
                results.append(self.ask("Which files can I upload?")["question"])
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=one_client) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(results, ["Which files can I upload?"] * 10)

    def test_newlines_in_question_are_sent_as_one_message(self):
        reply = self.ask("what is\npractice\nmode")
        self.assertEqual(reply["question"], "What is Practice Mode?")

    def test_unicode_question_works(self):
        self.assertIn("answer", self.ask("Salam 👋 what is VivaVoice?"))

    def test_second_server_on_same_port_is_refused(self):
        other = ChatbotServer(FaqBot(FAQS), host="127.0.0.1", port=self.server.port)
        with tests.quiet():
            self.assertFalse(other.start())

    def test_client_raises_error_when_server_is_offline(self):
        with self.assertRaises(OSError):
            chatbot_client.ask("hello", host="127.0.0.1", port=free_port(), timeout=1)


class WebSocketRouteTest(unittest.TestCase):
    """The browser's path: WebSocket /ws/chat -> FastAPI -> socket server."""

    @classmethod
    def setUpClass(cls):
        cls.server = ChatbotServer(FaqBot(FAQS), host="127.0.0.1", port=0)
        with tests.quiet():
            assert cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def test_websocket_gets_answer_through_socket_server(self):
        real_ask = chatbot_client.ask
        with patch.object(main.chatbot_client, "ask",
                          lambda q: real_ask(q, host="127.0.0.1", port=self.server.port)):
            with TestClient(main.app).websocket_connect("/ws/chat") as ws:
                ws.send_text("how is my answer graded")
                self.assertEqual(ws.receive_json()["question"], "How are answers graded?")
                ws.send_text("hi")
                self.assertIn("Vivi", ws.receive_json()["answer"])

    def test_websocket_says_offline_when_socket_server_is_down(self):
        with patch.object(main.chatbot_client, "ask", side_effect=ConnectionRefusedError()):
            with TestClient(main.app).websocket_connect("/ws/chat") as ws:
                ws.send_text("hello")
                self.assertIn("offline", ws.receive_json()["answer"])


if __name__ == "__main__":
    unittest.main()
