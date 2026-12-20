"""Tests for the input validation in backend/main.py, including a few API
calls through FastAPI's TestClient (the database is mocked)."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import re
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
from auth import hash_password


class ValidationHelpersTest(unittest.TestCase):

    def test_clean_text_trims_spaces(self):
        self.assertEqual(main.clean_text("  Software Testing  ", "Title"), "Software Testing")

    def test_clean_text_rejects_empty_required_value(self):
        with self.assertRaises(HTTPException) as caught:
            main.clean_text("   ", "Title")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("Title cannot be empty", caught.exception.detail)

    def test_clean_text_allows_empty_optional_value(self):
        self.assertEqual(main.clean_text("", "Course", required=False), "")

    def test_clean_text_rejects_too_long_value(self):
        with self.assertRaises(HTTPException):
            main.clean_text("x" * 101, "Title", max_length=100)

    def test_number_inside_range_is_accepted(self):
        self.assertEqual(main.check_number_range(5, "Questions", 3, 15), 5)
        self.assertEqual(main.check_number_range(3, "Questions", 3, 15), 3)
        self.assertEqual(main.check_number_range(15, "Questions", 3, 15), 15)

    def test_number_outside_range_is_rejected(self):
        for value in (2, 16, -1):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                main.check_number_range(value, "Questions", 3, 15)

    def test_valid_difficulties(self):
        for difficulty in ("Easy", "Medium", "Hard"):
            self.assertEqual(main.check_difficulty(difficulty), difficulty)

    def test_invalid_difficulty_is_rejected(self):
        for difficulty in ("easy", "Extreme", ""):
            with self.subTest(difficulty=difficulty), self.assertRaises(HTTPException):
                main.check_difficulty(difficulty)

    def test_allowed_file_types(self):
        for name in ("a.pdf", "b.DOCX", "c.txt"):
            main.check_file_type(name)       # no error

    def test_other_file_types_are_rejected(self):
        for name in ("virus.exe", "photo.png", "notes.doc", "", None):
            with self.subTest(name=name), self.assertRaises(HTTPException):
                main.check_file_type(name)


class PatternsTest(unittest.TestCase):

    def test_name_pattern(self):
        self.assertTrue(re.fullmatch(main.NAME_PATTERN, "Muhammad Farhan Khan"))
        self.assertTrue(re.fullmatch(main.NAME_PATTERN, "O'Neil"))
        self.assertIsNone(re.fullmatch(main.NAME_PATTERN, "Ali123"))
        self.assertIsNone(re.fullmatch(main.NAME_PATTERN, "1Ali"))

    def test_email_pattern(self):
        self.assertTrue(re.fullmatch(main.EMAIL_PATTERN, "name@gmail.com"))
        self.assertTrue(re.fullmatch(main.EMAIL_PATTERN, "f24.bsse@uni.edu.pk"))
        self.assertIsNone(re.fullmatch(main.EMAIL_PATTERN, "name@gmail"))
        self.assertIsNone(re.fullmatch(main.EMAIL_PATTERN, "namegmail.com"))

    def test_exam_code_pattern(self):
        self.assertTrue(re.fullmatch(main.EXAM_CODE_PATTERN, "VV-7K2QP"))
        self.assertIsNone(re.fullmatch(main.EXAM_CODE_PATTERN, "VV-7K2Q"))
        self.assertIsNone(re.fullmatch(main.EXAM_CODE_PATTERN, "vv-7k2qp"))

    def test_new_exam_code_matches_pattern(self):
        with patch.object(main, "exam_repo") as repo:
            repo.find_by_code.return_value = None      # code is not used yet
            self.assertTrue(re.fullmatch(main.EXAM_CODE_PATTERN, main.new_exam_code()))


class ApiTest(unittest.TestCase):
    """Calls the real API routes. TestClient is used WITHOUT 'with', so the
    startup code (MongoDB check) does not run."""

    def setUp(self):
        self.client = TestClient(main.app)
        self.good = {"name": "Ali Khan", "email": "ali@gmail.com", "recovery_email": "ali2@gmail.com",
                     "password": "Strong@123", "role": "student"}

    def register(self, **changes):
        return self.client.post("/api/register", json={**self.good, **changes})

    def test_register_rejects_admin_role(self):
        response = self.register(role="admin")
        self.assertEqual(response.status_code, 400)

    def test_register_rejects_name_with_numbers(self):
        response = self.register(name="Ali123")
        self.assertEqual(response.status_code, 400)
        self.assertIn("letters only", response.json()["detail"])

    def test_register_rejects_bad_email(self):
        self.assertEqual(self.register(email="not-an-email").status_code, 400)

    def test_register_rejects_same_recovery_email(self):
        response = self.register(recovery_email="ali@gmail.com")
        self.assertIn("different", response.json()["detail"])

    def test_register_rejects_weak_password(self):
        response = self.register(password="weak")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Password must contain", response.json()["detail"])

    def test_register_rejects_existing_email(self):
        with patch.object(main, "user_repo") as repo:
            repo.find_by_email.return_value = {"email": "ali@gmail.com"}
            response = self.register()
        self.assertEqual(response.status_code, 400)
        self.assertIn("already exists", response.json()["detail"])

    def test_missing_field_gives_friendly_message(self):
        response = self.client.post("/api/register", json={"name": "Ali"})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["detail"].startswith("Please check these fields"))

    def test_login_with_wrong_password_fails(self):
        user = {"_id": "x", "email": "ali@gmail.com", "password": hash_password("Strong@123"), "role": "student"}
        with patch.object(main, "user_repo") as repo:
            repo.find_by_email.return_value = user
            response = self.client.post("/api/login", json={"email": "ali@gmail.com", "password": "Wrong@123"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "Incorrect email or password.")

    def test_login_with_correct_password_returns_token(self):
        from bson import ObjectId
        user = {"_id": ObjectId(), "name": "Ali", "email": "ali@gmail.com",
                "password": hash_password("Strong@123"), "role": "student"}
        with patch.object(main, "user_repo") as repo:
            repo.find_by_email.return_value = user
            response = self.client.post("/api/login", json={"email": " ALI@gmail.com ", "password": "Strong@123"})
            repo.find_by_email.assert_called_with("ali@gmail.com")   # email is trimmed + lowercased
        self.assertEqual(response.status_code, 200)
        self.assertIn("token", response.json())
        self.assertNotIn("password", response.json()["user"])         # the hash is never sent

    def test_protected_route_needs_login(self):
        self.assertEqual(self.client.get("/api/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
