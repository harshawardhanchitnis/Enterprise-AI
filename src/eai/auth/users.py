"""Users and their roles, with scrypt-hashed passwords (Python's standard library; no new dependency).

Roles (the roadmap's three):
  developer  ask, search, trace impact, run the agent team, and request a change ticket
  data       everything a developer can, plus row-level data from the sample database
  approver   approve, edit or reject what the Action agent wants to write; read the audit log
A user can hold several roles. Nobody approves a change their own run requested (separation of duties).
Roles are managed from the command line (`eai users ...`). People may also create their own account on the
sign-in page (auth.allow_signup); it gets auth.signup_roles, which leave out approver by default.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

ROLES = ("developer", "data", "approver")
USERNAME = re.compile(r"^[a-z][a-z0-9_.-]{1,31}$")
MIN_PASSWORD = 10
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


class User(BaseModel):
    username: str
    display_name: str
    roles: list[str]
    disabled: bool = False

    def has(self, *roles: str) -> bool:
        return bool(set(roles) & set(self.roles))


class UserError(ValueError):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${b64(salt)}${b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), dklen=len(expected),
                                n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


# A fixed hash to compare against when the user does not exist, so a login takes as long either way.
_DUMMY = hash_password(secrets.token_hex(8))


class UserStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY, display_name TEXT NOT NULL, password TEXT NOT NULL,
                roles TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)""")

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _user(r: sqlite3.Row) -> User:
        return User(username=r["username"], display_name=r["display_name"], roles=json.loads(r["roles"]),
                    disabled=bool(r["disabled"]))

    @staticmethod
    def _check(username: str, roles: list[str], password: str | None) -> None:
        if not USERNAME.match(username):
            raise UserError("A username is 2 to 32 characters: lower-case letters, digits, '.', '_' or '-', "
                            "starting with a letter.")
        bad = [r for r in roles if r not in ROLES]
        if bad or not roles:
            raise UserError(f"Roles must be one or more of {list(ROLES)}; got {roles}.")
        if password is not None and len(password) < MIN_PASSWORD:
            raise UserError(f"A password needs at least {MIN_PASSWORD} characters.")

    def add(self, username: str, password: str, roles: list[str], display_name: str | None = None) -> User:
        roles = list(dict.fromkeys(roles))
        self._check(username, roles, password)
        with self._conn() as c:
            if c.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                raise UserError(f"User '{username}' already exists.")
            c.execute("INSERT INTO users VALUES (?, ?, ?, ?, 0, ?)",
                      (username, display_name or username, hash_password(password), json.dumps(roles),
                       datetime.now(UTC).isoformat(timespec="seconds")))
        return self.get(username)

    def get(self, username: str) -> User | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return self._user(r) if r else None

    def list(self) -> list[User]:
        with self._conn() as c:
            return [self._user(r) for r in c.execute("SELECT * FROM users ORDER BY username")]

    def set_roles(self, username: str, roles: list[str]) -> User:
        roles = list(dict.fromkeys(roles))
        self._check(username, roles, None)
        with self._conn() as c:
            if not c.execute("UPDATE users SET roles = ? WHERE username = ?", (json.dumps(roles), username)).rowcount:
                raise UserError(f"No user '{username}'.")
        return self.get(username)

    def set_password(self, username: str, password: str) -> None:
        if len(password) < MIN_PASSWORD:
            raise UserError(f"A password needs at least {MIN_PASSWORD} characters.")
        with self._conn() as c:
            if not c.execute("UPDATE users SET password = ? WHERE username = ?",
                             (hash_password(password), username)).rowcount:
                raise UserError(f"No user '{username}'.")

    def set_disabled(self, username: str, disabled: bool) -> None:
        with self._conn() as c:
            if not c.execute("UPDATE users SET disabled = ? WHERE username = ?", (int(disabled), username)).rowcount:
                raise UserError(f"No user '{username}'.")

    def authenticate(self, username: str, password: str) -> User | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        ok = check_password(password, r["password"] if r else _DUMMY)
        if not r or not ok or r["disabled"]:
            return None
        return self._user(r)
