"""/tutorial: a short guided first run for new players."""
import time

import discord
from discord import app_commands

from idiot import client
from idiot.features.economy import atomic as economy_atomic

from . import store
from .steps import FINISH_BONUS, STEPS, WHERE_NEXT, next_step

def checklist_embed(progress: store.Progress) -> discord.Embed:
    upcoming = next_step(progress.done)
    lines = []
    for step in STEPS:
        if step.id in progress.done:
            lines.append(f"✅ ~~{step.title}~~")
        elif step is upcoming:
            lines.append(f"➡️ **{step.title}** (+{step.reward:,})\n　{step.how}")
        else:
            lines.append(f"⬜ {step.title} (+{step.reward:,})")
    if progress.finished:
        lines.append(f"\n🎓 All done. Where next:\n{WHERE_NEXT}")
    else:
        lines.append(f"\nDo them in any order. Finish all {len(STEPS)} for a **{FINISH_BONUS:,}**-coin bonus.")
    return discord.Embed(title="📘 Getting started", description="\n".join(lines), color=discord.Color.blurple())


def done_text(finished_steps, progress: store.Progress) -> str:
    lines = [f"✅ Tutorial: **{step.title}** done, +{step.reward:,} coins." for step in finished_steps]
    if progress.finished:
        lines.append(f"🎓 That's the tutorial finished: +**{FINISH_BONUS:,}** bonus coins. Where next:\n{WHERE_NEXT}")
    else:
        upcoming = next_step(progress.done)
        lines.append(f"Next: **{upcoming.title}**. {upcoming.how}")
    return "\n".join(lines)


@app_commands.command(name="tutorial", description="New here? A few quick steps that pay you to learn the bot")
async def tutorial_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("The tutorial isn't available right now (Redis isn't set up).")
        return
    credited = await store.start(redis_client, interaction.user.id, time.time())
    progress = await store.progress(redis_client, interaction.user.id)
    text = None
    if credited:
        text = "You'd already done some of these: " + ", ".join(
            f"**{s.title}** (+{s.reward:,})" for s in credited) + "."
    await interaction.followup.send(text, embed=checklist_embed(progress), ephemeral=True)


async def on_completion(interaction: discord.Interaction, command) -> None:
    """Runs after every slash command finishes (see idiot/client.py)."""
    name = getattr(command, "qualified_name", command.name)
    if name == "tutorial" or interaction.user is None:
        return
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return
    user_id = interaction.user.id
    finished = await store.on_command(redis_client, user_id, name, time.time())
    if finished:
        text = done_text(finished, await store.progress(redis_client, user_id))
    elif await store.should_nudge(redis_client, user_id):
        text = "👋 New here? `/tutorial` walks you through the basics and pays you a few thousand coins for it."
    else:
        return
    try:
        await interaction.followup.send(text, ephemeral=True)
    except discord.HTTPException:
        # The command answered in a way a follow-up can't attach to (a pop-up
        # form, say). The step still counted; /tutorial shows it.
        pass


def register(tree: app_commands.CommandTree) -> None:
    tree.add_command(tutorial_cmd)
    if on_completion not in client.completion_hooks:
        client.completion_hooks.append(on_completion)
