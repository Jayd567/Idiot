"""Claude calls for text-chat replies."""

import asyncio
import logging

from idiot.chat.budget import record_mention_spend
from idiot.claude import create_message
from idiot.spend import CapReached
from idiot.spend import usage_cost_usd
from idiot.config import CLAUDE_MODEL
from idiot.prompt import SYSTEM_PROMPT, current_time_note

log = logging.getLogger("claude-bot")

CAP_REPLIES = {
    "day": "i'm out of juice for today. back tomorrow",
    "week": "i'm out of juice for the week. back monday",
}


def _call_claude(
    transcript: str,
    reply_target_line: str,
    question: str,
    images: list[dict],
    extra_context: str,
    guild_id: int | None,
):
    user_content: list[dict] = []
    for img in images:
        user_content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img["media_type"],
                    "data": img["data"],
                },
            }
        )
    user_content.append(
        {
            "type": "text",
            "text": (
                f"Recent channel messages:\n{transcript}\n\n"
                f"{reply_target_line}\n\n"
                f"{extra_context}"
                f"Question for you: {question}"
            ),
        }
    )
    return create_message(
        "mention",
        guild_id,
        model=CLAUDE_MODEL,
        max_tokens=60,
        temperature=0.9,
        system=SYSTEM_PROMPT + current_time_note(),
        messages=[{"role": "user", "content": user_content}],
    )


async def ask_claude(
    transcript: str,
    reply_target_line: str,
    question: str,
    images: list[dict],
    extra_context: str = "",
    user_id: int | None = None,
    guild_id: int | None = None,
) -> str:
    try:
        # The Anthropic SDK call is blocking (synchronous network I/O).
        # Running it directly inside this async function would freeze
        # Discord's event loop — including its heartbeat — for however long
        # the request takes, which eventually gets the bot disconnected.
        # asyncio.to_thread runs it on a worker thread instead.
        response = await asyncio.to_thread(
            _call_claude, transcript, reply_target_line, question, images, extra_context, guild_id
        )
        if user_id is not None:
            record_mention_spend(user_id, usage_cost_usd(getattr(response, "usage", None)))
        text = "".join(
            block.text for block in response.content if block.type == "text"
        ).strip()
        return text or "..."
    except CapReached as exc:
        # Another call reached the cap while this one gathered its context.
        return CAP_REPLIES[exc.period]
    except Exception:
        log.exception("Claude call failed")
        return "brain.exe crashed, try again"
