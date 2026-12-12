"""Local speech-to-text with NVIDIA Parakeet, run on the CPU by sherpa-onnx."""

import array
import asyncio
import logging
import shutil
import subprocess
import tarfile
import tempfile
import threading
import urllib.request
from pathlib import Path

import discord
import numpy as np

from idiot import ROOT
from idiot.config import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_SECONDS,
    SPEECH_THREADS,
    VOICE_CHANNELS,
    VOICE_SAMPLE_RATE,
)

log = logging.getLogger("claude-bot")

MODEL_NAME = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL_NAME}.tar.bz2"
MODEL_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
MODEL_DIR = ROOT / "data" / "models" / MODEL_NAME

SAMPLE_RATE = 16_000  # what Parakeet expects
SILENT_PEAK = 0.005  # quieter than this is just room noise (samples run -1 to 1)
QUIET_PEAK = 0.3  # Parakeet struggles with audio quieter than this
MAX_BOOST = 20
# Parakeet gets unreliable on long clips, so they're cut at a quiet moment
# somewhere between these lengths.
MIN_CHUNK_SECONDS = 10
MAX_CHUNK_SECONDS = 15

# Removes sounds too high-pitched for SAMPLE_RATE, which would otherwise come
# out as noise when call audio is downsampled.
_DOWNSAMPLE = VOICE_SAMPLE_RATE // SAMPLE_RATE
_LOW_PASS = np.sinc(np.arange(-48, 49) * 14_000 / VOICE_SAMPLE_RATE) * np.hamming(97)
_LOW_PASS = (_LOW_PASS / _LOW_PASS.sum()).astype(np.float32)

_recognizer = None
_recognizer_lock = threading.Lock()


def model_downloaded() -> bool:
    return all((MODEL_DIR / name).exists() for name in MODEL_FILES)


def _download_model() -> None:
    """Downloads the model once. Unpacks to a temporary folder first, so an
    interrupted download never looks finished."""
    log.info("Downloading the Parakeet speech model (~460 MB, one time)...")
    MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODEL_DIR.parent) as tmp:
        archive = Path(tmp) / "model.tar.bz2"
        with urllib.request.urlopen(MODEL_URL, timeout=60) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out, 1 << 20)
        with tarfile.open(archive) as tar:
            tar.extractall(tmp, filter="data")
        if MODEL_DIR.exists():
            shutil.rmtree(MODEL_DIR)
        (Path(tmp) / MODEL_NAME).rename(MODEL_DIR)


def _get_recognizer():
    """Loads Parakeet the first time someone speaks, then keeps it in memory.
    Locked because several threads can ask for it at once."""
    global _recognizer
    with _recognizer_lock:
        if _recognizer is None:
            import sherpa_onnx

            if not model_downloaded():
                _download_model()
            log.info("Loading the Parakeet speech model...")
            _recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(MODEL_DIR / "encoder.int8.onnx"),
                decoder=str(MODEL_DIR / "decoder.int8.onnx"),
                joiner=str(MODEL_DIR / "joiner.int8.onnx"),
                tokens=str(MODEL_DIR / "tokens.txt"),
                model_type="nemo_transducer",
                num_threads=SPEECH_THREADS,
            )
        return _recognizer


def decode_audio_file(raw: bytes) -> np.ndarray:
    """Any audio file to mono samples at SAMPLE_RATE."""
    result = subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-i", "pipe:0",
            "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1",
        ],
        input=raw, capture_output=True, check=True, timeout=60,
    )
    return np.frombuffer(result.stdout, "<i2").astype(np.float32) / 32768


def call_audio_to_mono(pcm: bytes) -> np.ndarray:
    """Discord's 16-bit call audio to mono samples at SAMPLE_RATE. sherpa-onnx
    can resample too, but prints to the console every time it does."""
    frame_bytes = 2 * VOICE_CHANNELS
    pcm = pcm[: len(pcm) // frame_bytes * frame_bytes]  # drop a cut-off last frame
    samples = np.frombuffer(pcm, "<i2").reshape(-1, VOICE_CHANNELS)
    mono = samples.mean(axis=1, dtype=np.float32) / 32768
    if len(mono) == 0:
        return mono
    padding = len(_LOW_PASS) // 2
    filtered = np.convolve(np.pad(mono, padding), _LOW_PASS, mode="valid")
    return filtered[::_DOWNSAMPLE].astype(np.float32)


def boost_if_quiet(audio: np.ndarray) -> np.ndarray:
    peak = float(np.abs(audio).max(initial=0))
    if peak == 0 or peak >= QUIET_PEAK:
        return audio
    return audio * min(QUIET_PEAK / peak, MAX_BOOST)


def split_at_silence(audio: np.ndarray) -> list[np.ndarray]:
    """Cuts long audio into chunks at the quietest moment available."""
    shortest, longest = MIN_CHUNK_SECONDS * SAMPLE_RATE, MAX_CHUNK_SECONDS * SAMPLE_RATE
    window = SAMPLE_RATE // 5  # compare 0.2 second stretches
    chunks = []
    while len(audio) > longest:
        stretches = audio[shortest:longest].reshape(-1, window)
        quietest = int((stretches**2).mean(axis=1).argmin())
        cut = shortest + quietest * window + window // 2
        chunks.append(audio[:cut])
        audio = audio[cut:]
    return chunks + [audio]


def _transcribe(audio: np.ndarray) -> str | None:
    if np.abs(audio).max(initial=0) < SILENT_PEAK:
        return None
    recognizer = _get_recognizer()
    texts = []
    for chunk in split_at_silence(audio):
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, np.ascontiguousarray(boost_if_quiet(chunk)))
        recognizer.decode_stream(stream)
        texts.append(stream.result.text.strip())
    return " ".join(filter(None, texts)) or None


def _transcribe_file(raw: bytes) -> str | None:
    """Blocking: the words in an audio file, or None if there aren't any."""
    try:
        return _transcribe(decode_audio_file(raw))
    except Exception:
        log.exception("Failed to transcribe audio file")
        return None


def transcribe_pcm(pcm: bytes) -> str | None:
    """Blocking: the words in raw call audio, or None if there aren't any."""
    try:
        return _transcribe(call_audio_to_mono(pcm))
    except Exception:
        log.exception("Failed to transcribe call audio")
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

            text = await asyncio.to_thread(_transcribe_file, raw)
            if text:
                parts.append(
                    f'[Voice message from {m.author.display_name}]: "{text}"'
                )

    return "\n".join(parts)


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
