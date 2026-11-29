"""Approvals bound to the exact payload they approve.

A person approves one write (for now: filing a change ticket). The approval token is signed (HMAC-SHA256)
over the SHA-256 hash of the payload's canonical JSON, the approver and the request ID. The tool that
performs the write checks the token against the payload it receives, so:

  * any edit to the payload, before or after approval, changes its hash and voids the approval;
  * an agent cannot approve its own write: it never holds the signing key, only tokens a person issued;
  * a token cannot be moved to another request or reused after it expires.

The key comes from EAI_APPROVAL_SECRET, or from a key file created on first use under data/ (git-ignored).
It never leaves the process and is never logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

TOKEN_VERSION = 1
MAX_AGE_SECONDS = 24 * 3600


class ApprovalError(ValueError):
    """An approval that does not hold: missing, malformed, forged, expired, or for another payload."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def payload_hash(payload: dict) -> str:
    """SHA-256 of the payload. A field set to null counts as absent, so adding an optional field (a ticket's patch)
    does not change the hash of payloads that do not use it."""
    present = {k: v for k, v in payload.items() if v is not None}
    return hashlib.sha256(canonical(present).encode("utf-8")).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class ApprovalSigner:
    def __init__(self, secret: bytes):
        if len(secret) < 16:
            raise ValueError("The approval key must be at least 16 bytes.")
        self._secret = secret

    @classmethod
    def from_key_file(cls, path: Path) -> ApprovalSigner:
        """EAI_APPROVAL_SECRET if set; else the key file, created with a random key the first time."""
        env = os.environ.get("EAI_APPROVAL_SECRET", "").strip()
        if env:
            return cls(env.encode("utf-8"))
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        return cls(path.read_bytes())

    def _mac(self, body: bytes) -> bytes:
        return hmac.new(self._secret, body, hashlib.sha256).digest()

    def sign(self, digest: str, approver: str, request_id: str, now: float | None = None) -> str:
        claims = {"v": TOKEN_VERSION, "h": digest, "by": approver, "req": request_id, "at": int(now or time.time())}
        body = canonical(claims).encode("utf-8")
        return f"{_b64(body)}.{_b64(self._mac(body))}"

    def verify(self, token: str | None, payload: dict, request_id: str | None = None, now: float | None = None) -> dict:
        """The token's claims if it approves exactly this payload; raises ApprovalError otherwise."""
        if not token:
            raise ApprovalError("approval_required", "This write needs a person's approval token.")
        try:
            body_part, mac_part = token.split(".")
            body, mac = _unb64(body_part), _unb64(mac_part)
            claims = json.loads(body)
        except (ValueError, json.JSONDecodeError) as exc:
            raise ApprovalError("approval_invalid", "The approval token is malformed.") from exc
        if not hmac.compare_digest(mac, self._mac(body)):
            raise ApprovalError("approval_invalid", "The approval token's signature does not verify.")
        if claims.get("v") != TOKEN_VERSION:
            raise ApprovalError("approval_invalid", "The approval token has an unknown version.")
        if request_id is not None and claims.get("req") != request_id:
            raise ApprovalError("approval_mismatch", "The approval token belongs to another request.")
        if (now or time.time()) - int(claims.get("at", 0)) > MAX_AGE_SECONDS:
            raise ApprovalError("approval_expired", "The approval has expired; approve the request again.")
        if not hmac.compare_digest(str(claims.get("h", "")), payload_hash(payload)):
            raise ApprovalError("approval_mismatch", "The payload differs from the one that was approved: an edit "
                                                     "voids an approval. Approve the current version.")
        return claims


def describe_token(token: str | None) -> str:
    """A token's claims, for logs, without the signature."""
    if not token:
        return "none"
    try:
        claims = json.loads(_unb64(token.split(".")[0]))
        return f"approval by {claims.get('by')} for {claims.get('req')} (payload {str(claims.get('h'))[:12]}...)"
    except (ValueError, json.JSONDecodeError):
        return "malformed"
