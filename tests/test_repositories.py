"""Tests for backend/repositories.py (Repository pattern) and backend/database.py
(Singleton pattern). The MongoDB collection is replaced with a MagicMock, so
we check WHICH database command each method sends, without a real database."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import unittest
from unittest.mock import MagicMock, call

from bson import ObjectId

import repositories
from database import Database, to_json


def with_mock_collection(repo_class):
    """Create a repository whose collection is a mock object."""
    repo = repo_class()
    repo.collection = MagicMock()
    return repo


class SingletonTest(unittest.TestCase):

    def test_database_is_always_the_same_object(self):
        self.assertIs(Database(), Database())

    def test_every_repository_shares_one_connection(self):
        self.assertIs(repositories.user_repo.collection.database.client,
                      repositories.exam_repo.collection.database.client)


class BaseRepositoryTest(unittest.TestCase):

    def setUp(self):
        self.repo = with_mock_collection(repositories.UserRepository)
        self.doc_id = ObjectId()

    def test_find_by_id(self):
        self.repo.find_by_id(self.doc_id)
        self.repo.collection.find_one.assert_called_once_with({"_id": self.doc_id})

    def test_insert_returns_new_id(self):
        self.repo.collection.insert_one.return_value.inserted_id = self.doc_id
        self.assertEqual(self.repo.insert({"name": "Ali"}), self.doc_id)

    def test_update_changes_only_given_fields(self):
        self.repo.update(self.doc_id, {"name": "Ali"})
        self.repo.collection.update_one.assert_called_once_with({"_id": self.doc_id}, {"$set": {"name": "Ali"}})

    def test_update_with_extra_filter(self):
        owner = ObjectId()
        self.repo.update(self.doc_id, {"title": "T"}, extra_filter={"owner_id": owner})
        self.repo.collection.update_one.assert_called_once_with(
            {"_id": self.doc_id, "owner_id": owner}, {"$set": {"title": "T"}})

    def test_delete(self):
        self.repo.delete(self.doc_id)
        self.repo.collection.delete_one.assert_called_once_with({"_id": self.doc_id})


class UserRepositoryTest(unittest.TestCase):

    def setUp(self):
        self.repo = with_mock_collection(repositories.UserRepository)

    def test_collection_name(self):
        self.assertEqual(repositories.UserRepository.collection_name, "users")

    def test_find_by_email(self):
        self.repo.find_by_email("ali@gmail.com")
        self.repo.collection.find_one.assert_called_once_with({"email": "ali@gmail.com"})

    def test_count_by_role(self):
        self.repo.collection.count_documents.return_value = 4
        self.assertEqual(self.repo.count_by_role("student"), 4)
        self.repo.collection.count_documents.assert_called_once_with({"role": "student"})

    def test_set_password_saves_hash(self):
        user_id = ObjectId()
        self.repo.set_password(user_id, "$2b$hash")
        self.repo.collection.update_one.assert_called_once_with({"_id": user_id}, {"$set": {"password": "$2b$hash"}})

    def test_unique_email_index(self):
        self.repo.ensure_unique_email()
        self.repo.collection.create_index.assert_called_once_with("email", unique=True)


class PasswordResetRepositoryTest(unittest.TestCase):

    def test_replace_keeps_only_one_request_per_user(self):
        repo = with_mock_collection(repositories.PasswordResetRepository)
        user_id = ObjectId()
        repo.replace_for_user(user_id, "hash", "expires", "created")
        # The old request is deleted BEFORE the new one is saved
        self.assertEqual(repo.collection.method_calls[0], call.delete_many({"user_id": user_id}))
        repo.collection.insert_one.assert_called_once_with(
            {"user_id": user_id, "token_hash": "hash", "expires_at": "expires", "created_at": "created"})


class ExamRepositoryTest(unittest.TestCase):

    def setUp(self):
        self.repo = with_mock_collection(repositories.ExamRepository)

    def test_find_by_code_without_practice_filter(self):
        self.repo.find_by_code("VV-ABCDE")
        self.repo.collection.find_one.assert_called_once_with({"code": "VV-ABCDE"})

    def test_find_by_code_with_practice_filter(self):
        self.repo.find_by_code("VV-ABCDE", practice=False)
        self.repo.collection.find_one.assert_called_once_with({"code": "VV-ABCDE", "practice": False})

    def test_owner_update_checks_owner(self):
        exam_id, owner_id = ObjectId(), ObjectId()
        self.repo.owner_update(exam_id, owner_id, {"published": True})
        self.repo.collection.update_one.assert_called_once_with(
            {"_id": exam_id, "owner_id": owner_id}, {"$set": {"published": True}})

    def test_stuck_exams_are_marked_failed(self):
        self.repo.mark_stuck_exams_failed()
        query, change = self.repo.collection.update_many.call_args[0]
        self.assertEqual(query, {"status": "Processing"})
        self.assertEqual(change["$set"]["status"], "Failed")


class ChunkRepositoryTest(unittest.TestCase):

    def test_chunks_are_saved_with_their_index(self):
        repo = with_mock_collection(repositories.ChunkRepository)
        exam_id = ObjectId()
        repo.insert_for_exam(exam_id, ["first", "second"])
        repo.collection.insert_many.assert_called_once_with([
            {"exam_id": exam_id, "index": 0, "text": "first"},
            {"exam_id": exam_id, "index": 1, "text": "second"},
        ])


class AttemptRepositoryTest(unittest.TestCase):

    def setUp(self):
        self.repo = with_mock_collection(repositories.AttemptRepository)
        self.attempt_id = ObjectId()

    def test_add_flag_pushes_to_list(self):
        self.repo.add_flag(self.attempt_id, {"type": "tab_switch"})
        self.repo.collection.update_one.assert_called_once_with(
            {"_id": self.attempt_id}, {"$push": {"flags": {"type": "tab_switch"}}})

    def test_set_question_fields_changes_one_question_only(self):
        self.repo.set_question_fields(self.attempt_id, 2, {"score": 8, "verdict": "Correct"})
        self.repo.collection.update_one.assert_called_once_with(
            {"_id": self.attempt_id},
            {"$set": {"questions.2.score": 8, "questions.2.verdict": "Correct"}})

    def test_set_question_fields_only_if_answer_unchanged(self):
        self.repo.set_question_fields(self.attempt_id, 0, {"score": 5}, only_if_answer="old answer")
        query = self.repo.collection.update_one.call_args[0][0]
        self.assertEqual(query, {"_id": self.attempt_id, "questions.0.answer": "old answer"})


class FaqRepositoryTest(unittest.TestCase):

    def setUp(self):
        self.repo = with_mock_collection(repositories.FaqRepository)

    def test_collection_name(self):
        self.assertEqual(repositories.FaqRepository.collection_name, "faqs")

    def test_list_all_is_sorted_by_order(self):
        self.repo.list_all()
        self.repo.collection.find.return_value.sort.assert_called_once_with("order", 1)

    def test_insert_many_saves_all(self):
        faqs = [{"question": "Q1"}, {"question": "Q2"}]
        self.repo.insert_many(faqs)
        self.repo.collection.insert_many.assert_called_once_with(faqs)

    def test_insert_many_with_empty_list_does_nothing(self):
        self.repo.insert_many([])
        self.repo.collection.insert_many.assert_not_called()


class HelpersTest(unittest.TestCase):

    def test_valid_id_text_becomes_object_id(self):
        text = str(ObjectId())
        self.assertEqual(str(repositories.to_object_id(text)), text)

    def test_invalid_id_text_gives_none(self):
        self.assertIsNone(repositories.to_object_id("not-an-id"))
        self.assertIsNone(repositories.to_object_id("12345"))

    def test_to_json_converts_object_ids_to_text(self):
        doc_id, owner_id = ObjectId(), ObjectId()
        result = to_json({"_id": doc_id, "owner_id": owner_id, "title": "T"})
        self.assertEqual(result, {"id": str(doc_id), "owner_id": str(owner_id), "title": "T"})

    def test_to_json_of_none_is_none(self):
        self.assertIsNone(to_json(None))


if __name__ == "__main__":
    unittest.main()
