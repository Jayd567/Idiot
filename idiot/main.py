"""Wires everything together and runs the bot."""

import asyncio
import importlib
import logging

import discord
from discord import app_commands

from idiot import command_switches, logs, notify, settings, spend
from idiot.chat.handler import on_message
from idiot.client import client, completion_hooks, tree
from idiot.command_sync import sync_commands
from idiot.config import DISCORD_TOKEN
from idiot.dashboard import server as dashboard
from idiot.redis_client import quick_redis
from idiot.voice import bridge
from idiot.voice.events import on_voice_state_update

log = logging.getLogger("claude-bot")

# Each module has register(tree), and optionally start_background_tasks(client, log).
FEATURES = (
    "idiot.features.economy.commands",
    "idiot.features.games.commands",
    "idiot.features.gambling.commands",
    "idiot.features.crypto.commands",
    "idiot.features.meme.commands",
    "idiot.features.restaurant.commands",
    "idiot.features.pets.commands",
    "idiot.features.activities.commands",
    "idiot.features.factory.commands",
    "idiot.features.fishing.commands",
    "idiot.features.housing.commands",
    "idiot.features.tutorial.commands",
    "idiot.moderation.commands",
)

_loaded_features = []
# asyncio only keeps weak references to tasks, so hold them here or they can
# be garbage-collected mid-run.
_background_tasks: set[asyncio.Task] = set()


def load_features() -> None:
    """Registers every feature's commands. One failing doesn't stop the rest."""
    for name in FEATURES:
        try:
            module = importlib.import_module(name)
            before = {command.name for command in tree.get_commands()}
            module.register(tree)
            _loaded_features.append(module)
            # idiot.features.<group>.commands; moderation has no group and is never switched off.
            parts = name.split(".")
            if parts[1] == "features":
                added = {command.name for command in tree.get_commands()} - before
                command_switches.remember(parts[2], added)
        except Exception:
            log.exception("Failed to load %s", name)


def _start_background_tasks() -> None:
    # on_ready fires again after some reconnects; only start these once.
    if _background_tasks:
        return
    jobs = [bridge.start(client), dashboard.start(client)]
    try:
        redis = quick_redis()
    except ValueError:
        log.exception("REDIS_URL is invalid, so spend history and saved settings are off")
    else:
        jobs += [settings.load_forever(redis), spend.flush_forever(redis, lambda guild_id: getattr(client.get_guild(guild_id), "name", "a server")), notify.run(client, redis)]
    for module in _loaded_features:
        if hasattr(module, "start_background_tasks"):
            jobs.append(module.start_background_tasks(client, log))
    for job in jobs:
        _background_tasks.add(asyncio.create_task(job))


def _register_moderation_buttons() -> None:
    # Matched by custom_id, so buttons on old posts still work after a restart.
    try:
        from idiot.moderation import engine
        client.add_dynamic_items(*engine.MOD_ACTION_DYNAMIC_ITEMS)
    except Exception:
        log.exception("Failed to register moderation buttons")
    try:
        from idiot.features.fishing.views import ReportButton
        client.add_dynamic_items(ReportButton)
    except Exception:
        log.exception("Failed to register the bottle Report button")


@client.event
async def on_ready() -> None:
    log.info("Logged in as %s (id=%s)", client.user, client.user.id)
    log.info("In %d guild(s): %s", len(client.guilds), [g.id for g in client.guilds])
    _start_background_tasks()
    _register_moderation_buttons()
    await sync_commands()


@tree.error
async def on_tree_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    # idiot-voice shares this bot account, so its /joincall and /leavecall
    # interactions arrive here too. Not ours to handle.
    if isinstance(error, app_commands.CommandNotFound):
        return
    log.exception("Unhandled app command error", exc_info=error)


@client.event
async def on_app_command_completion(interaction: discord.Interaction, command) -> None:
    for hook in completion_hooks:
        try:
            await hook(interaction, command)
        except Exception:
            log.exception("A command-completion hook failed")


@client.event
async def on_message_edit(before: discord.Message, after: discord.Message) -> None:
    from idiot.moderation import engine
    engine.hook_on_edit(client, before, after)


@client.event
async def on_member_join(member: discord.Member) -> None:
    from idiot.moderation import joins
    await joins.on_member_join(client, member)


client.event(on_message)
client.event(on_voice_state_update)


def run() -> None:
    logs.setup()
    load_features()
    try:
        client.run(DISCORD_TOKEN, log_handler=None)  # logs.setup() handles it
    except Exception:
        log.exception("Bot crashed")
        raise
