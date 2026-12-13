"""Shared Anthropic API client."""

from anthropic import Anthropic

from idiot import spend
from idiot.config import ANTHROPIC_API_KEY

client_anthropic = Anthropic(api_key=ANTHROPIC_API_KEY)


def create_message(source: str, **kwargs):
    """client_anthropic.messages.create, plus recording what the call cost."""
    response = client_anthropic.messages.create(**kwargs)
    spend.record(source, spend.usage_cost_usd(getattr(response, "usage", None)))
    return response
