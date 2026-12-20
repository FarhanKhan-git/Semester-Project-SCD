"""Tests for backend/auth.py: password rules, bcrypt hashing, JWT tokens and roles."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import datetime
import unittest
from unittest.mock import patch

import jwt
from bson import ObjectId
from fastapi import HTTPException

import auth


class PasswordRulesTest(unittest.TestCase):

    def test_strong_password_has_no_problems(self):
        self.assertEqual(auth.password_problems("Strong@123"), [])

    def test_short_password_is_reported(self):
        self.assertIn("at least 8 characters", auth.password_problems("Ab@1"))

    def test_missing_uppercase_is_reported(self):
        self.assertIn("one uppercase letter", auth.password_problems("weak@1234"))

    def test_missing_number_is_reported(self):
        self.assertIn("one number", auth.password_problems("Weak@Password"))

    def test_missing_special_character_is_reported(self):
        problems = auth.password_problems("Weak12345")
        self.assertTrue(any("special character" in p for p in problems))

    def test_space_does_not_count_as_special_character(self):
        problems = auth.password_problems("Weak 12345")
        self.assertTrue(any("special character" in p for p in problems))

    def test_empty_password_reports_every_rule(self):
        self.assertEqual(len(auth.password_problems("")), 4)


class PasswordHashingTest(unittest.TestCase):

    def test_hash_is_not_the_plain_password(self):
        hashed = auth.hash_password("Strong@123")
        self.assertNotEqual(hashed, "Strong@123")
        self.assertTrue(hashed.startswith("$2"))        # bcrypt format

    def test_correct_password_matches_hash(self):
        hashed = auth.hash_password("Strong@123")
        self.assertTrue(auth.check_password("Strong@123", hashed))

    def test_wrong_password_does_not_match(self):
        hashed = auth.hash_password("Strong@123")
        self.assertFalse(auth.check_password("Wrong@123", hashed))

    def test_same_password_gives_different_hashes(self):
        # bcrypt adds a random salt every time
        self.assertNotEqual(auth.hash_password("Strong@123"), auth.hash_password("Strong@123"))


class TokenTest(unittest.TestCase):

    def setUp(self):
        self.user_id = ObjectId()
        self.user = {"_id": self.user_id, "name": "Ali", "role": "student"}

    def test_token_contains_user_id_and_role(self):
        token = auth.create_token(str(self.user_id), "student")
        data = jwt.decode(token, auth.SECRET_KEY, algorithms=["HS256"])
        self.assertEqual(data["user_id"], str(self.user_id))
        self.assertEqual(data["role"], "student")

    def test_token_expires_after_token_hours(self):
        token = auth.create_token(str(self.user_id), "student")
        data = jwt.decode(token, auth.SECRET_KEY, algorithms=["HS256"])
        expires = datetime.datetime.fromtimestamp(data["exp"], datetime.timezone.utc)
        hours_left = (expires - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 3600
        self.assertAlmostEqual(hours_left, auth.TOKEN_HOURS, delta=0.1)

    def test_current_user_returns_the_logged_in_user(self):
        token = auth.create_token(str(self.user_id), "student")
        with patch.object(auth, "user_repo") as repo:
            repo.find_by_id.return_value = self.user
            self.assertEqual(auth.current_user(f"Bearer {token}"), self.user)
            repo.find_by_id.assert_called_once_with(self.user_id)

    def test_missing_header_gives_401(self):
        with self.assertRaises(HTTPException) as caught:
            auth.current_user("")
        self.assertEqual(caught.exception.status_code, 401)

    def test_fake_token_gives_401(self):
        with self.assertRaises(HTTPException) as caught:
            auth.current_user("Bearer not-a-real-token")
        self.assertEqual(caught.exception.status_code, 401)

    def test_token_signed_with_another_key_gives_401(self):
        fake = jwt.encode({"user_id": str(self.user_id), "role": "admin"}, "a-different-secret-key-used-by-a-hacker", algorithm="HS256")
        with self.assertRaises(HTTPException) as caught:
            auth.current_user(f"Bearer {fake}")
        self.assertEqual(caught.exception.status_code, 401)

    def test_expired_token_gives_401(self):
        old = jwt.encode({"user_id": str(self.user_id), "role": "student",
                          "exp": datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)},
                         auth.SECRET_KEY, algorithm="HS256")
        with self.assertRaises(HTTPException) as caught:
            auth.current_user(f"Bearer {old}")
        self.assertEqual(caught.exception.status_code, 401)

    def test_deleted_user_gives_401(self):
        token = auth.create_token(str(self.user_id), "student")
        with patch.object(auth, "user_repo") as repo:
            repo.find_by_id.return_value = None
            with self.assertRaises(HTTPException) as caught:
                auth.current_user(f"Bearer {token}")
        self.assertEqual(caught.exception.status_code, 401)


class RoleTest(unittest.TestCase):

    def test_allowed_role_passes(self):
        auth.require_role({"role": "examiner"}, "examiner", "admin")   # no error

    def test_other_role_gives_403(self):
        with self.assertRaises(HTTPException) as caught:
            auth.require_role({"role": "student"}, "examiner")
        self.assertEqual(caught.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
