"""Local speech-to-text with faster-whisper."""

import array
import asyncio
import io
import logging
import wave

import discord

from idiot.voice import gpu

gpu.register_dlls()

from faster_whisper import WhisperModel  # noqa: E402 - needs the DLLs above

from idiot.config import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_SECONDS,
    VOICE_CHANNELS,
    VOICE_SAMPLE_RATE,
    VOICE_SAMPLE_WIDTH,
    WHISPER_COMPUTE_TYPE,
    WHISPER_DEVICE,
    WHISPER_LANGUAGE,
    WHISPER_MODEL_SIZE,
)

log = logging.getLogger("claude-bot")

_whisper_model: WhisperModel | None = None

# Tripped permanently (for the life of the process) if a GPU-loaded model
# throws a CUDA/cuBLAS/cuDNN error the first time it actually runs
# inference. ctranslate2 loads its CUDA kernels lazily, so WhisperModel(...)
# can succeed even when the DLLs it needs aren't actually reachable --
# the failure only shows up on the first real transcribe() call. Without
# this, that one failure would otherwise repeat (and get silently
# swallowed as "no text detected") on every single future transcription.
_whisper_force_cpu = False


def _get_whisper_model() -> WhisperModel:
    """Lazily load the faster-whisper model on first use (not at startup),
    so the bot doesn't pay that cost/memory unless someone actually sends
    a voice message. Cached after that for the life of the process."""
    global _whisper_model
    if _whisper_model is None:
        device = "cpu" if _whisper_force_cpu else WHISPER_DEVICE
        compute_type = "int8" if _whisper_force_cpu else WHISPER_COMPUTE_TYPE
        log.info(
            "Loading faster-whisper model '%s' on %s/%s (first use, one-time)...",
            WHISPER_MODEL_SIZE, device, compute_type,
        )
        try:
            _whisper_model = WhisperModel(
                WHISPER_MODEL_SIZE, device=device, compute_type=compute_type
            )
        except Exception:
            # GPU init can fail for reasons that have nothing to do with
            # whether a GPU exists -- missing/mismatched CUDA runtime
            # libs, an architecture too new for this ctranslate2 build,
            # etc. Don't let that take the whole bot down; just fall
            # back to CPU so voice still works, only slower.
            if device != "cpu":
                log.exception(
                    "Failed to load faster-whisper on device=%s, falling back to CPU",
                    device,
                )
                _whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")
            else:
                raise
    return _whisper_model


def _is_cuda_related_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(needle in msg for needle in ("cublas", "cudnn", "cuda", "nvrtc", "nvidia"))


def _force_whisper_cpu_fallback() -> None:
    """Drop the current (broken) GPU model and force every future load to
    use CPU instead. Called when GPU inference fails mid-transcription --
    as opposed to at model-construction time, which _get_whisper_model
    already handles on its own."""
    global _whisper_model, _whisper_force_cpu
    if not _whisper_force_cpu:
        log.warning(
            "GPU transcription failed at runtime; falling back to CPU "
            "for the rest of this session (check CUDA/cuBLAS/cuDNN setup "
            "if this keeps happening)"
        )
    _whisper_force_cpu = True
    _whisper_model = None


def _transcribe_audio(raw: bytes, hotwords: str | None = None) -> str | None:
    """
    Blocking call: transcribe audio bytes to text via local faster-whisper.
    Returns None on failure or empty/silent audio.

    `hotwords` nudges whisper's decoding toward specific words it might
    otherwise mishear -- e.g. "idiot" said quickly/quietly sometimes comes
    out as "Eddie" since they're phonetically close. Only worth passing
    for short/ambiguous audio like the wake-word check; leave it None for
    normal transcription so it doesn't bias longer, unrelated speech.
    """
    try:
        model = _get_whisper_model()
        kwargs = {"beam_size": 5}
        if WHISPER_LANGUAGE:
            kwargs["language"] = WHISPER_LANGUAGE
        if hotwords:
            kwargs["hotwords"] = hotwords
        segments, _info = model.transcribe(io.BytesIO(raw), **kwargs)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return text or None
    except Exception as e:
        log.exception("Failed to transcribe audio")
        # A GPU model can construct successfully but still fail the
        # first time it actually runs (CUDA kernels/DLLs load lazily).
        # If that's what happened, fall back to CPU and retry this one
        # transcription immediately instead of leaving the bot silently
        # deaf for the rest of the session.
        if not _whisper_force_cpu and _is_cuda_related_error(e):
            _force_whisper_cpu_fallback()
            try:
                model = _get_whisper_model()
                kwargs = {"beam_size": 5}
                if WHISPER_LANGUAGE:
                    kwargs["language"] = WHISPER_LANGUAGE
                if hotwords:
                    kwargs["hotwords"] = hotwords
                segments, _info = model.transcribe(io.BytesIO(raw), **kwargs)
                text = " ".join(segment.text.strip() for segment in segments).strip()
                return text or None
            except Exception:
                log.exception("CPU fallback transcription also failed")
        return None


async def collect_audio_transcripts(*messages: discord.Message | None) -> str:
    """
    Transcribe any audio attachments (voice messages or regular audio
    files) on the given messages and return a text block for Claude.
    Returns "" if there's nothing to transcribe, skips anything over
    MAX_AUDIO_BYTES/MAX_AUDIO_SECONDS, and runs the (CPU-heavy, blocking)
    transcription in a thread so it doesn't stall Discord's event loop.
    """
    parts = []
    for m in messages:
        if m is None:
            continue
        for attachment in m.attachments:
            if not (attachment.content_type or "").startswith("audio/"):
                continue
            duration = getattr(attachment, "duration", None)
            if duration is not None and duration > MAX_AUDIO_SECONDS:
                log.info("Skipping audio attachment longer than %ss", MAX_AUDIO_SECONDS)
                continue
            if attachment.size and attachment.size > MAX_AUDIO_BYTES:
                log.info("Skipping oversized audio attachment (%s bytes)", attachment.size)
                continue
            try:
                raw = await attachment.read()
            except discord.HTTPException:
                log.exception("Failed to download audio attachment")
                continue

            text = await asyncio.to_thread(_transcribe_audio, raw)
            if text:
                parts.append(
                    f'[Voice message from {m.author.display_name}]: "{text}"'
                )

    return "\n".join(parts)


def _pcm_to_wav_bytes(pcm: bytes, sample_rate: int = VOICE_SAMPLE_RATE,
                       channels: int = VOICE_CHANNELS, sample_width: int = VOICE_SAMPLE_WIDTH) -> bytes:
    """Wrap raw PCM samples (what Discord's voice receive hands us) in a
    minimal in-memory WAV container so faster-whisper can read it."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(sample_width)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def pcm_rms(pcm: bytes) -> float:
    """Rough loudness (root-mean-square) of a chunk of 16-bit PCM audio,
    used to skip transcribing silence. audioop.rms() would normally do
    this but audioop was removed in Python 3.13, so it's done by hand."""
    if not pcm:
        return 0.0
    # Drop a trailing odd byte, if any, so array() doesn't choke on it.
    if len(pcm) % 2:
        pcm = pcm[:-1]
    if not pcm:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm)
    if not samples:
        return 0.0
    total = sum(s * s for s in samples)
    return (total / len(samples)) ** 0.5


def transcribe_pcm(pcm: bytes, sample_rate: int = VOICE_SAMPLE_RATE,
                     channels: int = VOICE_CHANNELS, sample_width: int = VOICE_SAMPLE_WIDTH,
                     hotwords: str | None = None) -> str | None:
    """Blocking call: transcribe raw voice-call PCM by wrapping it as a WAV
    and reusing the same faster-whisper path as voice message attachments."""
    wav_bytes = _pcm_to_wav_bytes(pcm, sample_rate, channels, sample_width)
    return _transcribe_audio(wav_bytes, hotwords=hotwords)
