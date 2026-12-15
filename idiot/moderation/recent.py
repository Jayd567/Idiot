"""The last few messages in each channel, so Gemini can read a message in context.

Kept in memory as messages arrive, rather than asking Discord for the
channel history on every message.
"""

from collections import OrderedDict, deque

KEPT_PER_CHANNEL = 6
MAX_CHANNELS = 500
MAX_LENGTH = 300

# channel id -> (message id, author name, text), oldest first
_channels: OrderedDict[int, deque] = OrderedDict()


def remember(channel_id: int, message_id: int, author: str, text: str) -> None:
    if not text:
        return
    messages = _channels.pop(channel_id, None) or deque(maxlen=KEPT_PER_CHANNEL)
    messages.append((message_id, author, text[:MAX_LENGTH]))
    _channels[channel_id] = messages
    while len(_channels) > MAX_CHANNELS:
        _channels.popitem(last=False)


def before(channel_id: int, message_id: int, count: int) -> list[tuple[str, str]]:
    """Up to count (author, text) pairs posted before that message, oldest first."""
    if count <= 0:
        return []
    earlier = [(author, text) for mid, author, text in _channels.get(channel_id, ()) if mid < message_id]
    return earlier[-count:]
