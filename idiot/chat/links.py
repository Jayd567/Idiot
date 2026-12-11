"""Fetches a linked page and reduces it to plain text."""

import logging
from html.parser import HTMLParser

import aiohttp

from idiot.config import LINK_FETCH_TIMEOUT_SECONDS, MAX_LINK_BYTES, MAX_LINK_TEXT_CHARS

log = logging.getLogger("claude-bot")


class _PageTextExtractor(HTMLParser):
    """Minimal HTML-to-text extractor — pulls visible text and the page
    title, skipping <script>/<style> content. Avoids pulling in a full
    HTML-parsing dependency for what's just a quick text skim."""

    def __init__(self):
        super().__init__()
        self.texts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip_depth += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data.strip())
        elif self._skip_depth == 0:
            stripped = data.strip()
            if stripped:
                self.texts.append(stripped)


async def fetch_link_summary(url: str) -> str | None:
    """
    Fetch a URL and return its visible text (truncated), only called when
    a link actually appears in what's being asked about. Returns None on
    any failure, non-HTML/text content, or oversized response — the
    caller just proceeds without link content in that case.
    """
    try:
        timeout = aiohttp.ClientTimeout(total=LINK_FETCH_TIMEOUT_SECONDS)
        headers = {"User-Agent": "Mozilla/5.0 (compatible; IdiotBot/1.0)"}
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as resp:
                content_type = resp.headers.get("Content-Type", "")
                if not (
                    "text/html" in content_type or "text/plain" in content_type
                ):
                    return None
                raw = await resp.content.read(MAX_LINK_BYTES)
    except Exception:
        log.exception("Failed to fetch link %s", url)
        return None

    text = raw.decode(errors="ignore")
    if "text/plain" in content_type:
        return text[:MAX_LINK_TEXT_CHARS] or None

    parser = _PageTextExtractor()
    try:
        parser.feed(text)
    except Exception:
        log.exception("Failed to parse HTML from %s", url)
        return None

    body = " ".join(parser.texts)[:MAX_LINK_TEXT_CHARS]
    title = " ".join(t for t in parser.title_parts if t).strip()
    if not body and not title:
        return None
    if title:
        return f"[Page title: {title}]\n{body}"
    return body
