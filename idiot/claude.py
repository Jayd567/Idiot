"""Shared Anthropic API client."""

from anthropic import Anthropic

from idiot.config import ANTHROPIC_API_KEY

client_anthropic = Anthropic(api_key=ANTHROPIC_API_KEY)
