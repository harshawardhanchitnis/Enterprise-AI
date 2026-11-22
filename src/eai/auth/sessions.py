"""Signed session tokens (JWT, HS256) and the login service.

A token carries only who the user is and when it expires. Roles are read from the user store on every
request, so taking a role away (or disabling a user) takes effect at once, not when the token expires.
The signing key comes from EAI_AUTH_SECRET, or from a key file created on first use under data/
(git-ignored); it is never logged. Repeated failed logins for one username are slowed down.
"""

from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

import jwt

from eai.auth.users import User, UserError, UserStore

ISSUER = "enterprise-ai-assistant"
FAILED_LIMIT = 5  # failed logins per username ...
FAILED_WINDOW = 300.0  # ... within this many seconds, before logins for it are refused for a while


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _key(path: Path) -> bytes:
    env = os.environ.get("EAI_AUTH_SECRET", "").strip()
    if env:
        return env.encode("utf-8")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
    return path.read_bytes()


class AuthService:
    def __init__(self, users: UserStore, key_path: Path, token_hours: float = 8.0, required: bool = True,
                 allow_signup: bool = False, signup_roles: tuple[str, ...] = ("developer", "data", "approver")):
        self.users = users
        self.required = required
        self.allow_signup = allow_signup and required
        self.signup_roles = list(signup_roles) or ["developer"]
        self.token_seconds = int(token_hours * 3600)
        self._secret = _key(key_path)
        self._failed: dict[str, deque] = defaultdict(deque)

    def issue(self, user: User, now: float | None = None) -> str:
        now = int(now or time.time())
        return jwt.encode({"sub": user.username, "iss": ISSUER, "iat": now, "exp": now + self.token_seconds},
                          self._secret, algorithm="HS256")

    def login(self, username: str, password: str) -> tuple[str, User]:
        now = time.monotonic()
        recent = self._failed[username]
        while recent and now - recent[0] > FAILED_WINDOW:
            recent.popleft()
        if len(recent) >= FAILED_LIMIT:
            raise AuthError(429, "Too many failed sign-ins for this user; wait a few minutes.")
        user = self.users.authenticate(username, password)
        if user is None:
            recent.append(now)
            raise AuthError(401, "Wrong username or password.")
        recent.clear()
        return self.issue(user), user

    def signup(self, username: str, password: str, display_name: str | None = None) -> tuple[str, User]:
        """Create an account with the sign-up roles and sign it in."""
        if not self.allow_signup:
            raise AuthError(403, "Creating accounts here is turned off; ask the admin to run `eai users add`.")
        try:
            user = self.users.add(username, password, self.signup_roles, (display_name or "").strip() or None)
        except UserError as exc:
            raise AuthError(409 if "already exists" in str(exc) else 422, str(exc)) from exc
        return self.issue(user), user

    def user_from_token(self, token: str) -> User:
        try:
            claims = jwt.decode(token, self._secret, algorithms=["HS256"], issuer=ISSUER,
                                options={"require": ["sub", "exp", "iat", "iss"]})
        except jwt.ExpiredSignatureError as exc:
            raise AuthError(401, "Your session has expired; sign in again.") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError(401, "Not signed in.") from exc
        user = self.users.get(claims["sub"])
        if user is None or user.disabled:
            raise AuthError(401, "This account is no longer active.")
        return user
