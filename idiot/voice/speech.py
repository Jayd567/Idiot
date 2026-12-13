"""Text-to-speech with Edge TTS."""

import logging

import edge_tts

from idiot.config import EDGE_TTS_VOICE

log = logging.getLogger("claude-bot")


async def synthesize_speech(text: str, voice: str = EDGE_TTS_VOICE) -> bytes | None:
    """Turn a reply into spoken audio (mp3 bytes) via Edge TTS. Returns
    None on failure so the caller can just skip playback rather than
    crash the voice session over a flaky TTS request."""
    try:
        communicate = edge_tts.Communicate(text, voice)
        chunks = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                chunks.append(chunk["data"])
        data = b"".join(chunks)
        return data or None
    except Exception:
        log.exception("Edge TTS synthesis failed")
        return None
