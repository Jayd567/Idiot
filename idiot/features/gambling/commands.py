"""Slash commands for gambling: /coinflip, /slots, /roulette, /blackjack,
/scratch (singleplayer) and /horserace (multiplayer). Same shape as
economy/commands.py and games/commands.py: this is the only file in
gambling/ that knows what a Discord interaction is.

Deliberately NO cooldown checks anywhere in this file -- per the design,
the only gate on playing any of these is having enough coins to cover the
bet, which wagering.place_bet() already enforces.
"""
import logging

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic  # reuses economy's Redis client, not a second connection
from . import coinflip, slots, roulette, scratch, wagering
from .views import BlackjackView, ScratchView, HorseRaceLobbyView
from .config import MIN_BET, MAX_BET, COINFLIP_PAYOUT_MULTIPLIER, HORSE_RACE_MIN_HORSES, HORSE_RACE_MAX_HORSES

log = logging.getLogger("claude-bot")

# Same purpose as games/commands.py's _active_users -- keeps someone from
# opening a second Blackjack hand (or scratch card) while one is still in
# progress. coinflip/slots/roulette resolve instantly in a single
# response, so there's never an "active" state to collide with for those.
_active_blackjack_users: set[int] = set()
_active_scratch_users: set[int] = set()

# One horse race lobby/race at a time per CHANNEL (not per user, since
# it's multiplayer -- several people are all watching/clicking the same
# message), so a second /horserace can't be started on top of one still
# running in the same channel.
_active_race_channels: set[int] = set()


def _release(user_id: int):
    _active_blackjack_users.discard(user_id)


def _release_scratch(user_id: int):
    _active_scratch_users.discard(user_id)


def _release_race(channel_id: int):
    _active_race_channels.discard(channel_id)


async def _require_redis(interaction: discord.Interaction):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send(
            "Gambling isn't set up on this bot right now (Redis isn't installed/configured)."
        )
    return redis_client


BetAmount = app_commands.Range[int, MIN_BET, MAX_BET]


# --- /coinflip -------------------------------------------------------------

@app_commands.command(name="coinflip", description=f"Bet on a coin flip ({MIN_BET:,}-{MAX_BET:,} coins)")
@app_commands.describe(call="Heads or tails", bet="How much to wager")
@app_commands.choices(call=[
    app_commands.Choice(name="Heads", value="heads"),
    app_commands.Choice(name="Tails", value="tails"),
])
async def coinflip_cmd(interaction: discord.Interaction, call: app_commands.Choice[str], bet: BetAmount):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    if not await wagering.place_bet(redis_client, interaction.user.id, interaction.guild.id, bet):
        await interaction.followup.send(f"You don't have {bet:,} coins to bet.")
        return

    result, won = coinflip.flip(call.value)
    emoji = "🪙"
    if won:
        gross = int(round(bet * COINFLIP_PAYOUT_MULTIPLIER))
        net = await wagering.pay_winnings(redis_client, interaction.user.id, interaction.guild.id, gross)
        embed = discord.Embed(
            title=f"{emoji} {result.capitalize()}! You won.",
            description=f"You called **{call.value}** and won **{net:,}** coins.",
            color=discord.Color.green(),
        )
    else:
        embed = discord.Embed(
            title=f"{emoji} {result.capitalize()}. You lost.",
            description=f"You called **{call.value}** and lost **{bet:,}** coins.",
            color=discord.Color.red(),
        )
    await interaction.followup.send(embed=embed)


# --- /slots ------------------------------------------------------------

@app_commands.command(name="slots", description=f"Spin the slots ({MIN_BET:,}-{MAX_BET:,} coins)")
@app_commands.describe(bet="How much to wager")
async def slots_cmd(interaction: discord.Interaction, bet: BetAmount):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    if not await wagering.place_bet(redis_client, interaction.user.id, interaction.guild.id, bet):
        await interaction.followup.send(f"You don't have {bet:,} coins to bet.")
        return

    reels = slots.spin()
    multiplier = slots.evaluate(reels)
    reel_display = " | ".join(reels)

    if multiplier > 0:
        gross = int(round(bet * multiplier))
        net = await wagering.pay_winnings(redis_client, interaction.user.id, interaction.guild.id, gross)
        if multiplier == 1.0:
            desc = f"Push — your **{bet:,}** coins are back."
            color = discord.Color.light_grey()
        else:
            desc = f"You won **{net:,}** coins!"
            color = discord.Color.green()
        title = "🎰 " + reel_display
    else:
        desc = f"You lost **{bet:,}** coins."
        color = discord.Color.red()
        title = "🎰 " + reel_display

    embed = discord.Embed(title=title, description=desc, color=color)
    await interaction.followup.send(embed=embed)


# --- /roulette ------------------------------------------------------------

_ROULETTE_BET_CHOICES = [
    app_commands.Choice(name="Straight number (35:1)", value="straight"),
    app_commands.Choice(name="Red (1:1)", value="red"),
    app_commands.Choice(name="Black (1:1)", value="black"),
    app_commands.Choice(name="Even (1:1)", value="even"),
    app_commands.Choice(name="Odd (1:1)", value="odd"),
]


@app_commands.command(name="roulette", description=f"Bet on a spin of roulette ({MIN_BET:,}-{MAX_BET:,} coins)")
@app_commands.describe(
    bet_type="What to bet on",
    bet="How much to wager",
    number="The number to bet on (0-36), only used for a straight bet",
)
@app_commands.choices(bet_type=_ROULETTE_BET_CHOICES)
async def roulette_cmd(
    interaction: discord.Interaction,
    bet_type: app_commands.Choice[str],
    bet: BetAmount,
    number: app_commands.Range[int, 0, 36] = None,
):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if bet_type.value == "straight" and number is None:
        await interaction.response.send_message("Pick a number (0-36) for a straight bet.")
        return

    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    if not await wagering.place_bet(redis_client, interaction.user.id, interaction.guild.id, bet):
        await interaction.followup.send(f"You don't have {bet:,} coins to bet.")
        return

    result = roulette.spin()
    color_name = roulette.color_of(result)
    multiplier = roulette.evaluate(bet_type.value, number, result)
    color_emoji = {"red": "🔴", "black": "⚫", "green": "🟢"}[color_name]

    if multiplier > 0:
        gross = int(round(bet * multiplier))
        net = await wagering.pay_winnings(redis_client, interaction.user.id, interaction.guild.id, gross)
        desc = f"You won **{net:,}** coins!"
        color = discord.Color.green()
    else:
        desc = f"You lost **{bet:,}** coins."
        color = discord.Color.red()

    embed = discord.Embed(
        title=f"🎡 {result} {color_emoji}",
        description=desc,
        color=color,
    )
    await interaction.followup.send(embed=embed)


# --- /blackjack ------------------------------------------------------------

@app_commands.command(name="blackjack", description=f"Play a hand of Blackjack ({MIN_BET:,}-{MAX_BET:,} coins)")
@app_commands.describe(bet="How much to wager")
async def blackjack_cmd(interaction: discord.Interaction, bet: BetAmount):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_blackjack_users:
        await interaction.response.send_message("Finish your current hand first.")
        return

    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    if not await wagering.place_bet(redis_client, interaction.user.id, interaction.guild.id, bet):
        await interaction.followup.send(f"You don't have {bet:,} coins to bet.")
        return

    _active_blackjack_users.add(interaction.user.id)
    view = BlackjackView(
        owner_id=interaction.user.id,
        guild_id=interaction.guild.id,
        bet=bet,
        redis_client=redis_client,
        on_finish=lambda: _release(interaction.user.id),
    )
    embed = view.embed(reveal_dealer=False)
    message = await interaction.followup.send(embed=embed, view=view)
    view.message = message
    await view.resolve_at_deal(interaction)


# --- /scratch ------------------------------------------------------------

@app_commands.command(name="scratch", description=f"Scratch a hidden 3x3 card -- match 3 to win big ({MIN_BET:,}-{MAX_BET:,} coins)")
@app_commands.describe(bet="Ticket price")
async def scratch_cmd(interaction: discord.Interaction, bet: BetAmount):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_scratch_users:
        await interaction.response.send_message("Finish your current scratch card first.")
        return

    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    if not await wagering.place_bet(redis_client, interaction.user.id, interaction.guild.id, bet):
        await interaction.followup.send(f"You don't have {bet:,} coins to bet.")
        return

    _active_scratch_users.add(interaction.user.id)
    grid = scratch.generate_grid()
    view = ScratchView(
        owner_id=interaction.user.id,
        guild_id=interaction.guild.id,
        bet=bet,
        grid=grid,
        redis_client=redis_client,
        on_finish=lambda: _release_scratch(interaction.user.id),
    )
    embed = view.embed()
    embed.description = "Pick 3 hidden cells. Match all 3 to win big."
    message = await interaction.followup.send(embed=embed, view=view)
    view.message = message


# --- /horserace ------------------------------------------------------------

@app_commands.command(
    name="horserace",
    description=f"Start a multiplayer horse race ({HORSE_RACE_MIN_HORSES}-{HORSE_RACE_MAX_HORSES} riders, {MIN_BET:,}-{MAX_BET:,} coins each)",
)
@app_commands.describe(bet="How much every rider (including you) stakes to join")
async def horserace_cmd(interaction: discord.Interaction, bet: BetAmount):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.channel_id in _active_race_channels:
        await interaction.response.send_message("There's already a race running (or forming) in this channel.")
        return

    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    # The host is entrant #1, staking the same bet everyone else will.
    if not await wagering.place_bet(redis_client, interaction.user.id, interaction.guild.id, bet):
        await interaction.followup.send(f"You don't have {bet:,} coins to open a {bet:,}-coin race.")
        return

    _active_race_channels.add(interaction.channel_id)
    view = HorseRaceLobbyView(
        host_id=interaction.user.id,
        bet=bet,
        guild_id=interaction.guild.id,
        redis_client=redis_client,
        on_finish=lambda: _release_race(interaction.channel_id),
    )
    view.add_entrant(interaction.user.id, interaction.user.display_name)
    message = await interaction.followup.send(embed=view.lobby_embed(), view=view)
    view.message = message


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as economy.commands and
    games.commands."""
    tree.add_command(coinflip_cmd)
    tree.add_command(slots_cmd)
    tree.add_command(roulette_cmd)
    tree.add_command(blackjack_cmd)
    tree.add_command(scratch_cmd)
    tree.add_command(horserace_cmd)
