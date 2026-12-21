"""Tests for the online version (Vercel) and the login security: the admin password,
the saved secret key, the limit for wrong logins and working without background threads."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import re
import threading
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

import auth
import config
import grader
import ingestion
import mailer
import main

ROOT = Path(__file__).resolve().parent.parent


class FakeAttempts:
    """Counts wrong logins in a dictionary instead of MongoDB."""

    def __init__(self):
        self.counts = {}

    def count(self, key, now):
        return self.counts.get(key, 0)

    def add(self, key, now, expires_at):
        self.counts[key] = self.counts.get(key, 0) + 1


class LoginLimitTest(unittest.TestCase):
    def setUp(self):
        self.users, self.attempts = MagicMock(), FakeAttempts()
        self.user = {"_id": "1", "name": "Ali", "email": "ali@test.com", "role": "student",
                     "password": auth.hash_password("Strong@123")}
        self.users.find_by_email.side_effect = lambda email: self.user if email == "ali@test.com" else None
        for name, fake in (("user_repo", self.users), ("login_attempt_repo", self.attempts)):
            patcher = patch.object(main, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(main.app)      # without "with": the startup code does not run

    def login(self, password, email="ali@test.com"):
        return self.client.post("/api/login", json={"email": email, "password": password}).status_code

    def test_correct_password_logs_in(self):
        self.assertEqual(self.login("Strong@123"), 200)
        self.assertEqual(self.attempts.counts, {})

    def test_too_many_wrong_logins_are_blocked(self):
        for _ in range(main.MAX_WRONG_LOGINS):
            self.assertEqual(self.login("Wrong@123"), 400)
        self.assertEqual(self.login("Strong@123"), 429)   # even the right password has to wait

    def test_one_address_cannot_try_many_accounts(self):
        with patch.object(main, "MAX_WRONG_LOGINS_PER_ADDRESS", 3):
            for number in range(3):
                self.assertEqual(self.login("Wrong@123", f"user{number}@test.com"), 400)
            self.assertEqual(self.login("Wrong@123", "another@test.com"), 429)

    def test_login_without_a_password_is_gone(self):
        reply = self.client.post("/api/login-recovery", json={"email": "a@b.co", "recovery_email": "c@d.co"})
        self.assertIn(reply.status_code, (404, 405))


class AdminPasswordTest(unittest.TestCase):
    def prepare(self, admin, password="", online=False):
        self.repo = MagicMock()
        with patch.object(main, "user_repo", self.repo), patch.object(config, "ON_VERCEL", online), \
                patch.object(config, "get_setting", lambda name, *rest: password), tests.quiet():
            main.prepare_admin(admin)

    def created_password(self):
        return self.repo.insert.call_args.args[0]["password"]

    def test_laptop_uses_the_default_password(self):
        self.prepare(None)
        self.assertTrue(auth.check_password("Admin@123", self.created_password()))

    def test_online_never_uses_the_default_password(self):
        self.prepare(None, online=True)
        self.repo.insert.assert_not_called()

    def test_admin_password_setting_is_used(self):
        self.prepare(None, "Private#456", online=True)
        self.assertTrue(auth.check_password("Private#456", self.created_password()))

    def test_weak_admin_password_is_refused(self):
        self.prepare(None, "abc", online=True)
        self.repo.insert.assert_not_called()

    def test_existing_admin_gets_the_new_password(self):
        self.prepare({"_id": 1, "password": auth.hash_password("Admin@123")}, "Private#456")
        self.assertTrue(auth.check_password("Private#456", self.repo.set_password.call_args.args[1]))

    def test_existing_admin_is_kept_without_the_setting(self):
        self.prepare({"_id": 1, "password": auth.hash_password("Changed#1")})
        self.repo.set_password.assert_not_called()

    def test_two_servers_creating_the_admin_together(self):
        with patch.object(main, "user_repo") as repo, patch.object(config, "get_setting", return_value=""):
            repo.insert.side_effect = DuplicateKeyError("same email")
            main.prepare_admin(None)      # must not raise


class SecretKeyTest(unittest.TestCase):
    def test_saved_key_is_used_when_env_has_none(self):
        repo = MagicMock()
        repo.get_or_create.return_value = "k" * 64
        with patch.object(auth, "SECRET_KEY", "old"), patch.object(config, "get_setting", return_value=""):
            auth.use_saved_secret_key(repo)
            self.assertEqual(auth.SECRET_KEY, "k" * 64)

    def test_key_from_env_wins(self):
        repo = MagicMock()
        with patch.object(auth, "SECRET_KEY", "mine"), patch.object(config, "get_setting", return_value="mine"):
            auth.use_saved_secret_key(repo)
            self.assertEqual(auth.SECRET_KEY, "mine")
        repo.get_or_create.assert_not_called()


class NoBackgroundWorkOnlineTest(unittest.TestCase):
    """Online, the slow jobs must be finished before the function returns."""

    def setUp(self):
        self.threads = []
        self.remember = lambda *args, **kwargs: self.threads.append(threading.current_thread())
        patcher = patch.object(config, "ON_VERCEL", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_document(self):
        with patch.object(ingestion, "process_document", self.remember):
            ingestion.start_in_background(1, "a.txt", b"text", 3)
        self.assertEqual(self.threads, [threading.current_thread()])

    def test_grading(self):
        service = grader.grading_service
        with patch.object(service, "_grade_one", self.remember):
            service.submit(1, 0, "answer", "source", "question", 2, 0)
        self.assertEqual(self.threads, [threading.current_thread()])

    def test_email(self):
        with patch.object(mailer, "get_mailer") as get_mailer, tests.quiet():
            get_mailer.return_value.send.side_effect = self.remember
            mailer.send_in_background("a@b.co", "Subject", "Body")
        self.assertEqual(self.threads, [threading.current_thread()])


class DeploymentFilesTest(unittest.TestCase):
    def test_vercel_installs_the_same_packages(self):
        def names(lines):
            return {re.match(r"[\w-]+", line).group() for line in lines if line.strip()}
        project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        listed = re.search(r"dependencies = \[(.*?)\n\]", project, re.S).group(1)
        needed = names((ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").splitlines())
        self.assertEqual(names(re.findall(r'"(.+?)"', listed)), needed - {"httpx"})   # httpx: tests only


if __name__ == "__main__":
    unittest.main()
