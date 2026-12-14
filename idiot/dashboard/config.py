"""Dashboard settings, read from .env."""

import os

from idiot import ROOT


def _number(value: str) -> int | None:
    """None for a missing or mistyped value, so a bad .env line can't stop the bot starting."""
    value = value.strip()
    return int(value) if value.isdigit() else None


CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET") or None
OWNER_ID = _number(os.environ.get("DASHBOARD_OWNER_ID", ""))
PORT = _number(os.environ.get("DASHBOARD_PORT") or "8080")

REDIRECT_URI = f"http://localhost:{PORT}/auth/callback"
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
TOKEN_URL = "https://discord.com/api/oauth2/token"
API_BASE = "https://discord.com/api/v10"

SECRET_PATH = ROOT / "data" / "dashboard_secret"
SESSION_COOKIE = "idiot_session"
SESSION_SECONDS = 7 * 24 * 3600
