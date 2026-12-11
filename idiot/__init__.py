"""Idiot, a Discord bot. See README.md."""

from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

# Loaded here so it happens before any submodule reads os.environ.
load_dotenv(ROOT / ".env")
