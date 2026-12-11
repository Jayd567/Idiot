"""Images, GIFs, embeds and YouTube previews, converted into Claude image blocks."""

import base64
import io
import logging
from urllib.parse import parse_qsl
from urllib.parse import urlencode
from urllib.parse import urlparse
from urllib.parse import urlunparse

import aiohttp
import discord
from PIL import Image
from PIL import ImageSequence

from idiot.config import (
    LINK_FETCH_TIMEOUT_SECONDS,
    MAX_EMBED_TEXT_CHARS,
    MAX_GIF_FRAMES,
    MAX_IMAGES_PER_REQUEST,
    MAX_IMAGE_BYTES,
)

log = logging.getLogger("claude-bot")


def sniff_image_media_type(data: bytes) -> str | None:
    """
    Determine the real image format from its file signature (magic bytes)
    rather than trusting Discord's reported content_type, which can be
    wrong — e.g. Discord sometimes labels a PNG as image/webp. Claude's
    API rejects the request outright if the declared media_type doesn't
    match the actual bytes, so this is the source of truth.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def extract_gif_frames(data: bytes, max_frames: int = MAX_GIF_FRAMES) -> list[bytes]:
    """
    Decode an animated GIF and return up to max_frames PNG-encoded frames,
    sampled evenly across the animation (in playback order), using
    ImageSequence.Iterator so each frame is properly composited (handles
    partial-frame/disposal GIFs correctly rather than just raw frame data).
    Returns an empty list if the GIF has only one frame (not animated) or
    can't be decoded.
    """
    try:
        im = Image.open(io.BytesIO(data))
        n_frames = getattr(im, "n_frames", 1)
    except Exception:
        log.exception("Failed to open GIF for frame extraction")
        return []

    if n_frames <= 1:
        return []

    if n_frames <= max_frames:
        wanted_indices = set(range(n_frames))
    else:
        wanted_indices = {
            round(i * (n_frames - 1) / (max_frames - 1)) for i in range(max_frames)
        }

    frames: list[bytes] = []
    try:
        for idx, frame in enumerate(ImageSequence.Iterator(im)):
            if idx in wanted_indices:
                buf = io.BytesIO()
                frame.convert("RGB").save(buf, format="PNG")
                frames.append(buf.getvalue())
            if idx >= max(wanted_indices):
                break
    except Exception:
        log.exception("Failed while iterating GIF frames")
        return []

    return frames


async def collect_images(
    *messages: discord.Message | None,
) -> tuple[list[dict], bool]:
    """
    Download image attachments from the given messages (skipping None) and
    return (images, had_animated_gif):
    - images: Anthropic-ready {"media_type", "data"} dicts, most recent
      message's images last. An animated GIF becomes several PNG frames
      (see extract_gif_frames) instead of one entry, since Claude can only
      see a GIF's first frame otherwise.
    - had_animated_gif: True if any attachment was a multi-frame GIF, so
      the caller can add an explanatory note for Claude.
    Silently skips non-images, unreadable formats, oversized files, and
    stops at MAX_IMAGES_PER_REQUEST.
    """
    images = []
    had_animated_gif = False
    for m in messages:
        if m is None:
            continue
        for attachment in m.attachments:
            if len(images) >= MAX_IMAGES_PER_REQUEST:
                return images, had_animated_gif
            # Use content_type only as a cheap pre-filter (skip obvious
            # non-images like PDFs/videos without downloading them); the
            # real media_type used for the API call comes from sniffing
            # the actual bytes below, since Discord's reported type can
            # be wrong.
            if attachment.content_type and not attachment.content_type.startswith(
                "image/"
            ):
                continue
            if attachment.size and attachment.size > MAX_IMAGE_BYTES:
                log.info("Skipping oversized image attachment (%s bytes)", attachment.size)
                continue
            try:
                raw = await attachment.read()
            except discord.HTTPException:
                log.exception("Failed to download attachment")
                continue
            media_type = sniff_image_media_type(raw)
            if media_type is None:
                log.info("Skipping attachment with unrecognized image format")
                continue

            if media_type == "image/gif":
                frames = extract_gif_frames(raw)
                if frames:
                    had_animated_gif = True
                    for frame_png in frames:
                        if len(images) >= MAX_IMAGES_PER_REQUEST:
                            return images, had_animated_gif
                        images.append(
                            {
                                "media_type": "image/png",
                                "data": base64.standard_b64encode(frame_png).decode(
                                    "ascii"
                                ),
                            }
                        )
                    continue  # don't also add the raw single-frame gif

            images.append(
                {
                    "media_type": media_type,
                    "data": base64.standard_b64encode(raw).decode("ascii"),
                }
            )
    return images, had_animated_gif


def _normalize_image_bytes(raw: bytes) -> bytes | None:
    """
    Re-encode arbitrary image bytes as a clean RGB PNG via PIL. Used for
    images pulled from a URL (embeds, YouTube thumbnails) rather than a
    direct Discord attachment, since those can come back corrupted,
    hotlink-blocked (some sites serve a tiny placeholder graphic instead
    of the real image without a browser-like request), or in an odd color
    mode (CMYK, animated WebP, etc.) — Claude's API rejects that outright
    with a bare "Could not process image" instead of degrading gracefully.
    Forcing everything through PIL first means we either get a clean image
    or we find out here and just skip it, instead of the API call failing.
    Returns None if PIL can't open/decode/re-encode it at all.
    """
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()  # force full decode now so corrupt data raises here, not later
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="PNG")
        return buf.getvalue()
    except Exception as e:
        # Routine, expected failure path — untrusted web images regularly
        # come back corrupted, hotlink-blocked, or in a format Pillow's
        # bundled libwebp chokes on (some animated WebPs raise "could not
        # create decoder object" even though they're valid files). This is
        # already handled gracefully by the caller skipping the image, so
        # log it quietly instead of an ERROR-level stack trace.
        log.info("Skipping image that failed to decode (%s: %s)", type(e).__name__, e)
        return None


async def fetch_image_from_url(url: str) -> dict | None:
    """
    Download an image from an arbitrary URL (an embed's image/thumbnail, a
    YouTube thumbnail, etc.) and return it as an Anthropic-ready image
    dict, or None on any failure, oversize response, or non-image/
    unreadable data. Always re-encoded to a clean PNG via
    _normalize_image_bytes (see there for why).
    """
    try:
        timeout = aiohttp.ClientTimeout(total=LINK_FETCH_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.content.read(MAX_IMAGE_BYTES + 1)
    except Exception:
        log.exception("Failed to fetch image from %s", url)
        return None

    if len(raw) > MAX_IMAGE_BYTES:
        log.info("Skipping oversized embed/thumbnail image from %s", url)
        return None

    if sniff_image_media_type(raw) is None:
        return None

    normalized = _normalize_image_bytes(raw)
    if normalized is None:
        return None

    return {
        "media_type": "image/png",
        "data": base64.standard_b64encode(normalized).decode("ascii"),
    }


def _force_discord_png(url: str) -> str | None:
    """
    If `url` is hosted on a Discord CDN/media-proxy domain, return a
    variant with format=png forced via the query string — Discord's proxy
    converts whatever the original was (WebP, a GIF frame, etc.) to a
    plain PNG server-side on request. Used as a fallback when we can't
    decode an image locally at all (e.g. some Pillow/libwebp builds throw
    "could not create decoder object" on certain WebP files, animated or
    not — a local packaging quirk, not something the file itself is doing
    wrong). Returns None for non-Discord URLs, since the param only works
    there.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    host = parsed.netloc.lower()
    if not host.endswith("discordapp.net") and not host.endswith("discordapp.com"):
        return None
    query = dict(parse_qsl(parsed.query))
    query["format"] = "png"
    return urlunparse(parsed._replace(query=urlencode(query)))


async def _fetch_raw_bytes(url: str) -> bytes | None:
    """Plain download with the shared size cap, no decoding. Returns None
    on any failure, non-200 status, or oversize response."""
    try:
        timeout = aiohttp.ClientTimeout(total=LINK_FETCH_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.content.read(MAX_IMAGE_BYTES + 1)
    except Exception:
        log.info("Failed to fetch %s", url)
        return None

    if len(raw) > MAX_IMAGE_BYTES:
        log.info("Skipping oversized visual from %s", url)
        return None
    return raw


async def fetch_visual_from_url(
    url: str | None, proxy_url: str | None = None
) -> tuple[list[dict], bool]:
    """
    Download a picture from an embed's image/thumbnail/video field and
    return (images, had_animated_gif) — same shape as collect_images. If
    it's an animated GIF, it gets split into sampled frames just like an
    uploaded one (see extract_gif_frames), which matters here because GIFs
    sent via Discord's built-in GIF picker (Tenor/Klipy) or pasted as a
    plain link arrive as an EMBED, not a file attachment, so they'd
    otherwise never go through collect_images at all.

    Tries, in order: the original url, Discord's proxied copy (proxy_url,
    when given), then a format=png-forced variant of whichever of those is
    Discord-hosted — that last one is a fallback for local decode failures
    (some Pillow/libwebp builds can't open certain WebP files at all), and
    only costs an extra request when the earlier attempts actually failed.
    Returns ([], False) if nothing in that chain decodes.
    """
    candidates: list[str] = []
    for u in (url, proxy_url):
        if u and u not in candidates:
            candidates.append(u)
    for u in list(candidates):
        forced = _force_discord_png(u)
        if forced and forced not in candidates:
            candidates.append(forced)

    for candidate in candidates:
        raw = await _fetch_raw_bytes(candidate)
        if raw is None:
            continue

        media_type = sniff_image_media_type(raw)
        if media_type is None:
            continue  # not a still image we can read (e.g. an mp4)

        if media_type == "image/gif":
            frames = extract_gif_frames(raw)
            if frames:
                return (
                    [
                        {
                            "media_type": "image/png",
                            "data": base64.standard_b64encode(f).decode("ascii"),
                        }
                        for f in frames
                    ],
                    True,
                )

        normalized = _normalize_image_bytes(raw)
        if normalized is not None:
            return (
                [
                    {
                        "media_type": "image/png",
                        "data": base64.standard_b64encode(normalized).decode("ascii"),
                    }
                ],
                False,
            )

    return [], False


def _describe_embed(embed: discord.Embed) -> str | None:
    """Render one Discord embed (a link preview, another bot's rich embed,
    etc.) as a short text block for Claude. Returns None if it has nothing
    useful in it (e.g. an embed that's just an image with no text)."""
    parts = []
    if embed.title:
        parts.append(f"title: {embed.title}")
    if embed.description:
        parts.append(f"description: {embed.description}")
    if embed.author and embed.author.name:
        parts.append(f"author: {embed.author.name}")
    for field in embed.fields[:5]:
        parts.append(f"{field.name}: {field.value}")
    if embed.footer and embed.footer.text:
        parts.append(f"footer: {embed.footer.text}")
    if embed.url:
        parts.append(f"url: {embed.url}")
    if not parts:
        return None
    return " | ".join(parts)[:MAX_EMBED_TEXT_CHARS]


async def collect_embed_context(
    *messages: discord.Message | None, max_images: int = MAX_IMAGES_PER_REQUEST
) -> tuple[str, list[dict], bool]:
    """
    Pull text + images out of any Discord embeds attached to the given
    messages — link previews, other bots' rich embeds, and (importantly)
    GIFs sent via Discord's built-in GIF picker (Tenor/Klipy) or pasted as
    a bare link, which Discord delivers as an embed rather than a file
    attachment, so collect_images alone never sees them. Returns
    (text_block, images, had_animated_gif), all empty/False if there's
    nothing to pull, so ordinary messages pay nothing extra. Only called
    for the current message and whatever it's replying to.
    """
    text_parts = []
    images: list[dict] = []
    had_animated_gif = False
    seen_urls: set[str] = set()

    for m in messages:
        if m is None:
            continue
        for embed in m.embeds:
            described = _describe_embed(embed)
            if described:
                text_parts.append(f"[Embed] {described}")

            # Try each candidate visual in order and stop at the first one
            # that actually decodes — image/thumbnail/video on one embed
            # are usually the same picture at different sizes (or a video
            # we can't read), not separate content worth all sending. Each
            # candidate carries its proxy_url too (Discord's own cached
            # copy), which fetch_visual_from_url can fall back to — and
            # force to PNG — if the original fails to decode locally.
            candidate_pairs = []
            if embed.image and (embed.image.url or embed.image.proxy_url):
                candidate_pairs.append((embed.image.url, embed.image.proxy_url))
            if embed.thumbnail and (embed.thumbnail.url or embed.thumbnail.proxy_url):
                candidate_pairs.append((embed.thumbnail.url, embed.thumbnail.proxy_url))
            if embed.video and (embed.video.url or embed.video.proxy_url):
                candidate_pairs.append((embed.video.url, embed.video.proxy_url))

            for image_url, proxy_url in candidate_pairs:
                if len(images) >= max_images:
                    break
                dedup_key = image_url or proxy_url
                if dedup_key in seen_urls:
                    continue
                seen_urls.add(dedup_key)
                new_images, animated = await fetch_visual_from_url(
                    image_url, proxy_url=proxy_url
                )
                if new_images:
                    images.extend(new_images[: max_images - len(images)])
                    had_animated_gif = had_animated_gif or animated
                    break

    return "\n".join(text_parts), images, had_animated_gif


async def fetch_youtube_info(url: str) -> tuple[str | None, dict | None]:
    """
    Fetch a YouTube video's title/channel via the public oEmbed endpoint
    (no API key needed) plus its thumbnail image. Returns
    (text_summary, thumbnail_image) — either can be None on failure, in
    which case the caller just skips that part.
    """
    text_summary = None
    thumb_image = None
    try:
        timeout = aiohttp.ClientTimeout(total=LINK_FETCH_TIMEOUT_SECONDS)
        oembed_url = f"https://www.youtube.com/oembed?url={url}&format=json"
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(oembed_url) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                else:
                    data = None
    except Exception:
        log.exception("Failed to fetch YouTube oEmbed for %s", url)
        data = None

    if data:
        title = data.get("title")
        author = data.get("author_name")
        thumbnail_url = data.get("thumbnail_url")
        if title:
            text_summary = f'YouTube video titled "{title}"'
            if author:
                text_summary += f" by {author}"
            text_summary += (
                f" ({url}). You can't watch it — you only know the title, "
                "channel, and thumbnail, so comment on that, don't pretend "
                "to know what happens in it."
            )
        if thumbnail_url:
            thumb_image = await fetch_image_from_url(thumbnail_url)

    return text_summary, thumb_image
