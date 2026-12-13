"""Recent warnings and errors from a log file written by idiot/logs.py."""

import re
from dataclasses import dataclass
from pathlib import Path

PROBLEM_LEVELS = {"WARNING", "ERROR", "CRITICAL"}
LINE_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\w+)\s+([^:]+): (.*)$")


@dataclass(frozen=True)
class LogLine:
    time: str
    level: str
    source: str
    message: str


def recent_problems(path: Path, limit: int = 5, tail_bytes: int = 262_144) -> list[LogLine]:
    """Newest first. Only reads the end of the file, since logs run to 10 MB."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            start = max(0, f.tell() - tail_bytes)
            f.seek(start)
            text = f.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return []

    lines = text.splitlines()
    if start > 0:
        lines = lines[1:]  # probably cut off mid-line

    problems = []
    for line in reversed(lines):
        match = LINE_RE.match(line)
        if match and match[2] in PROBLEM_LEVELS:
            problems.append(LogLine(*match.groups()))
            if len(problems) == limit:
                break
    return problems
