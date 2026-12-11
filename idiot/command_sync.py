"""Syncs slash commands without wiping the ones idiot-voice registers."""

import logging

import discord
from discord.http import Route as _DiscordRoute

from idiot.client import client, tree

log = logging.getLogger("claude-bot")

# Old commands nothing handles any more, so they're allowed to disappear.
# Don't add joincall or leavecall: idiot-voice owns those, and listing them
# would delete them from the server on every restart.
RETIRED_COMMAND_NAMES = {"joincall2", "leavecall2", "eat"}


async def _fetch_foreign_commands(guild: discord.Guild) -> list[dict]:
    """Commands registered in this server by idiot-voice rather than by us."""
    try:
        route = _DiscordRoute(
            "GET", "/applications/{application_id}/guilds/{guild_id}/commands",
            application_id=client.application_id, guild_id=guild.id,
        )
        existing = await client.http.request(route)
    except Exception:
        log.exception("Failed to fetch existing guild commands for %s (foreign-command check)", guild.id)
        return []
    our_names = {cmd.name for cmd in tree.get_commands(guild=guild)} | {
        cmd.name for cmd in tree.get_commands()
    }
    return [
        c for c in existing
        if c.get("name") not in our_names and c.get("name") not in RETIRED_COMMAND_NAMES
    ]


async def _restore_foreign_commands(guild: discord.Guild, foreign: list[dict]) -> None:
    """Puts back the commands that syncing ours removed."""
    for cmd in foreign:
        try:
            route = _DiscordRoute(
                "POST", "/applications/{application_id}/guilds/{guild_id}/commands",
                application_id=client.application_id, guild_id=guild.id,
            )
            body = {
                k: v for k, v in cmd.items()
                if k in (
                    "name", "description", "type", "options",
                    "default_member_permissions", "dm_permission", "nsfw",
                )
            }
            await client.http.request(route, json=body)
            log.info(
                "Restored non-Python guild command '%s' in guild %s (owned by idiot-voice)",
                cmd.get("name"), guild.id,
            )
        except Exception:
            log.exception(
                "Failed to restore foreign guild command %r in guild %s",
                cmd.get("name"), guild.id,
            )


async def sync_commands() -> None:
    """Pushes our slash commands to every server.

    Syncing replaces a server's whole command list, which would delete the
    ones idiot-voice registered, so those are saved first and restored after."""
    for guild in client.guilds:
        try:
            foreign = await _fetch_foreign_commands(guild)
            # Global commands can take an hour to appear; per-server is instant.
            tree.copy_global_to(guild=guild)
            synced = await tree.sync(guild=guild)
            log.info("Synced %d slash command(s) to %s (%s)", len(synced), guild.name, guild.id)
            await _restore_foreign_commands(guild, foreign)
        except Exception:
            log.exception("Failed to sync slash commands for guild %s", guild.id)
