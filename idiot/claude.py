"""Shared Anthropic API client."""

import time

from anthropic import Anthropic

from idiot import spend
from idiot.config import ANTHROPIC_API_KEY

client_anthropic = Anthropic(api_key=ANTHROPIC_API_KEY)


def create_message(source: str, guild_id: int | None, **kwargs):
    """client_anthropic.messages.create, refused past a spend cap, plus recording what the call cost.

    guild_id is the server the call is for, None in DMs.
    """
    period = spend.cap_reached(guild_id, time.time())
    if period:
        raise spend.CapReached(period)
    response = client_anthropic.messages.create(**kwargs)
    spend.record(source, spend.usage_cost_usd(getattr(response, "usage", None)), guild_id=guild_id)
    return response
