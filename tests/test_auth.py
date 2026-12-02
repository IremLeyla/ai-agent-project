"""Demo login: hashes only, default deny, lockout after repeated failures."""

import os
import unittest
from unittest import mock

from company_assistant import auth
from company_assistant.api import EMPLOYEES


class LoginTests(unittest.TestCase):
    def setUp(self):
        auth._failures.clear()
        env = {f"AUTH_{e.upper()}": auth.hash_password(f"pw-{e}") for e in EMPLOYEES}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        auth._failures.clear()

    def test_correct_password_signs_in_that_employee_only(self):
        employee = auth.verify_login("maya", "pw-maya", EMPLOYEES)
        self.assertEqual(employee.role, "customer_success")

    def test_maya_cannot_become_priya_with_her_own_password(self):
        self.assertIsNone(auth.verify_login("priya", "pw-maya", EMPLOYEES))

    def test_unknown_employee_and_missing_hash_are_denied(self):
        self.assertIsNone(auth.verify_login("mallory", "pw-maya", EMPLOYEES))
        with mock.patch.dict(os.environ, {"AUTH_LEO": ""}):
            self.assertIsNone(auth.verify_login("leo", "pw-leo", EMPLOYEES))
            self.assertFalse(auth.login_configured(list(EMPLOYEES)))

    def test_hash_never_contains_the_password(self):
        stored = auth.hash_password("maya-secret")
        self.assertNotIn("maya-secret", stored)
        self.assertNotEqual(stored, auth.hash_password("maya-secret"))  # new salt each time

    def test_lockout_after_repeated_failures_even_with_right_password(self):
        for _ in range(auth.MAX_FAILED_ATTEMPTS):
            self.assertIsNone(auth.verify_login("priya", "guess", EMPLOYEES))
        self.assertGreater(auth.seconds_locked("priya"), 0)
        self.assertIsNone(auth.verify_login("priya", "pw-priya", EMPLOYEES))
        self.assertIsNotNone(auth.verify_login("maya", "pw-maya", EMPLOYEES))  # others unaffected


if __name__ == "__main__":
    unittest.main()
