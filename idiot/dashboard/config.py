"""Dashboard settings, read from .env."""

import os

from idiot import ROOT

CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET") or None
OWNER_ID = int(os.environ["DASHBOARD_OWNER_ID"]) if os.environ.get("DASHBOARD_OWNER_ID") else None
PORT = int(os.environ.get("DASHBOARD_PORT", "8080"))

REDIRECT_URI = f"http://localhost:{PORT}/auth/callback"
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
TOKEN_URL = "https://discord.com/api/oauth2/token"
API_BASE = "https://discord.com/api/v10"

SECRET_PATH = ROOT / "data" / "dashboard_secret"
SESSION_COOKIE = "idiot_session"
SESSION_SECONDS = 7 * 24 * 3600
