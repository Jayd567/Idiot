"""The login cookie: a JSON payload plus an HMAC signature."""

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from idiot.dashboard.config import SESSION_SECONDS


@dataclass(frozen=True)
class Session:
    user_id: int
    name: str
    avatar_url: str | None
    guild_ids: tuple[int, ...]
    csrf: str
    expires: float


def load_secret(path: Path) -> bytes:
    if path.exists():
        return path.read_bytes()
    # Anyone who can read this file can forge a login, so only the owner may.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    secret = secrets.token_bytes(32)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(secret)
    return secret


def new_session(user_id: int, name: str, avatar_url: str | None, guild_ids: tuple[int, ...], now: float) -> Session:
    return Session(user_id, name, avatar_url, guild_ids, secrets.token_urlsafe(32), now + SESSION_SECONDS)


def encode(session: Session, secret: bytes) -> str:
    payload = json.dumps({
        "uid": session.user_id,
        "name": session.name,
        "avatar": session.avatar_url,
        "guilds": list(session.guild_ids),
        "csrf": session.csrf,
        "exp": session.expires,
    }).encode()
    return f"{_b64(payload)}.{_b64(_sign(payload, secret))}"


def decode(value: str, secret: bytes, now: float) -> Session | None:
    try:
        payload_part, sig_part = value.split(".")
        payload = _unb64(payload_part)
        if not hmac.compare_digest(_unb64(sig_part), _sign(payload, secret)):
            return None
        data = json.loads(payload)
        session = Session(
            int(data["uid"]), data["name"], data["avatar"],
            tuple(int(g) for g in data["guilds"]), data["csrf"], float(data["exp"]),
        )
    except (ValueError, KeyError, TypeError, binascii.Error):
        return None
    return session if session.expires > now else None


def _sign(payload: bytes, secret: bytes) -> bytes:
    return hmac.new(secret, payload, hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
