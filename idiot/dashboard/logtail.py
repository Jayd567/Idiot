"""Reads the end of the bot's log (idiot/logs.py) and idiot-voice's (idiot-voice/src/log.ts)."""

import datetime
import re
from dataclasses import dataclass
from pathlib import Path

PROBLEM_LEVELS = {"WARNING", "ERROR", "CRITICAL"}
BOT_LINE_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\w+)\s+([^:]+): (.*)$")
VOICE_LINE_RE = re.compile(r"^\[(\d{4}-\d\d-\d\dT[\d:.]+Z)\] \[(\w+)\] (.*)$")
VOICE_LEVELS = {"LOG": "INFO", "WARN": "WARNING", "ERROR": "ERROR", "FATAL": "CRITICAL"}


@dataclass(frozen=True)
class LogLine:
    time: str
    level: str
    source: str
    message: str


def _parse_bot(line: str) -> LogLine | None:
    match = BOT_LINE_RE.match(line)
    return LogLine(*match.groups()) if match else None


def _parse_voice(line: str) -> LogLine | None:
    match = VOICE_LINE_RE.match(line)
    if not match:
        return None
    stamp, level, message = match.groups()
    when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    return LogLine(when.strftime("%Y-%m-%d %H:%M:%S"), VOICE_LEVELS.get(level, level), "idiot-voice", message)


PARSERS = {"bot": _parse_bot, "voice": _parse_voice}


def read_log(path: Path, kind: str, limit: int | None = 1000, tail_bytes: int = 524_288) -> list[LogLine]:
    """Oldest first. Only reads the end of the file, since logs run to 10 MB.
    Lines that don't start an entry, like a traceback's, belong to the entry above."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            start = max(0, f.tell() - tail_bytes)
            f.seek(start)
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    lines = text.splitlines()
    if start > 0:
        lines = lines[1:]  # probably cut off mid-line

    parse = PARSERS[kind]
    entries: list[LogLine] = []
    for line in lines:
        entry = parse(line)
        if entry is not None:
            entries.append(entry)
        elif entries:
            last = entries[-1]
            entries[-1] = LogLine(last.time, last.level, last.source, f"{last.message}\n{line}")
    return entries if limit is None else entries[-limit:]


def recent_problems(path: Path, limit: int = 5, tail_bytes: int = 262_144) -> list[LogLine]:
    """Newest first."""
    problems = [line for line in read_log(path, "bot", limit=None, tail_bytes=tail_bytes) if line.level in PROBLEM_LEVELS]
    return problems[::-1][:limit]
