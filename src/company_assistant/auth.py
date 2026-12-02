"""Demo login so an employee cannot simply pick another person's profile.

This stands in for company single sign-on, which the project scope excludes.
Each fictional employee has a demo password. Only a salted scrypt hash is
stored, in `.env` (git-ignored), as AUTH_<EMPLOYEE_ID>=<salt_hex>$<hash_hex>.
Default deny: an employee without a configured hash cannot log in.
"""

import hashlib
import hmac
import os
import secrets
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

from company_assistant.models import EmployeeContext

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def _stored_hash(employee_id: str) -> str | None:
    value = os.getenv(f"AUTH_{employee_id.upper()}", "").strip()
    return value or None


def login_configured(employee_ids: list[str]) -> bool:
    return all(_stored_hash(e) for e in employee_ids)


# Failed attempts per employee, kept in the server process (not in the browser),
# so refreshing the page does not reset the lockout.
_failures: dict[str, tuple[int, float]] = {}
_failures_lock = threading.Lock()


def seconds_locked(employee_id: str) -> int:
    with _failures_lock:
        _, locked_until = _failures.get(employee_id, (0, 0.0))
    return max(0, int(locked_until - time.time()))


def _record(employee_id: str, success: bool) -> None:
    with _failures_lock:
        if success:
            _failures.pop(employee_id, None)
            return
        count, _ = _failures.get(employee_id, (0, 0.0))
        count += 1
        if count >= MAX_FAILED_ATTEMPTS:
            _failures[employee_id] = (0, time.time() + LOCKOUT_SECONDS)
        else:
            _failures[employee_id] = (count, 0.0)


def verify_login(
    employee_id: str, password: str, employees: dict[str, EmployeeContext]
) -> EmployeeContext | None:
    """Return the employee only if the password matches and they are not locked out."""

    if seconds_locked(employee_id):
        return None
    employee = _check(employee_id, password, employees)
    _record(employee_id, employee is not None)
    return employee


def _check(
    employee_id: str, password: str, employees: dict[str, EmployeeContext]
) -> EmployeeContext | None:
    employee = employees.get(employee_id)
    stored = _stored_hash(employee_id) if employee else None
    if employee is None or stored is None or "$" not in stored:
        return None
    salt_hex, expected = stored.split("$", 1)
    try:
        actual = hash_password(password, bytes.fromhex(salt_hex)).split("$", 1)[1]
    except ValueError:
        return None
    # Constant-time comparison, so timing does not reveal how close a guess was.
    return employee if hmac.compare_digest(actual, expected) else None
