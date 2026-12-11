"""Slash commands for the meme coin market: /meme price, /meme buy,
/meme sell, /meme portfolio, /meme launchpad view, /meme launchpad buy.
Same shape as crypto/commands.py: the only file here that knows what a
Discord interaction is.

Unlike crypto's fixed 5-coin dict, the meme roster changes at runtime, so
symbol options use autocomplete against the live roster (or the queue, for
launchpad commands) instead of a static @app_commands.choices() list.
"""
import asyncio
import logging
import time

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import price_impact
from . import lifecycle, prices, portfolio
from .config import (
    INDEX_SYMBOL, INDEX_NAME, MIN_TRADE_COINS, MAX_TRADE_COINS,
    PRICE_TICK_INTERVAL_SECONDS, LAUNCHPAD_DURATION_SECONDS,
    LAUNCHPAD_DISCOUNT_PRICE, NETWORK_CONGESTION_MESSAGE,
)

log = logging.getLogger("claude-bot")


def _format_price(price: float) -> str:
    return f"{price:,.4f}" if price < 10 else f"{price:,.2f}"


async def _require_redis(interaction: discord.Interaction):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send(
            "Meme coin trading isn't set up on this bot right now (Redis isn't installed/configured)."
        )
    return redis_client


async def _live_symbol_autocomplete(interaction: discord.Interaction, current: str):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    roster = await lifecycle.get_live_roster(redis_client)
    matches = [c for c in roster if current.lower() in c.symbol.lower()]
    return [app_commands.Choice(name=c.name, value=c.symbol) for c in matches[:25]]


async def _queued_symbol_autocomplete(interaction: discord.Interaction, current: str):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    queue = await lifecycle.get_queue(redis_client)
    matches = [c for c in queue if current.lower() in c.symbol.lower()]
    return [app_commands.Choice(name=c.name, value=c.symbol) for c in matches[:25]]


class LaunchpadGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="launchpad", description="The meme coin launchpad queue")

    @app_commands.command(name="view", description="See coins currently in the launchpad queue")
    async def view(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        queue = await lifecycle.get_queue(redis_client)
        if not queue:
            await interaction.followup.send("The launchpad queue is empty right now.")
            return

        lines = []
        for coin in queue:
            remaining = max(0, int(LAUNCHPAD_DURATION_SECONDS - (time.time() - coin.queued_at)))
            minutes_left = remaining // 60
            lines.append(f"**{coin.name}** — {minutes_left}m left @ {_format_price(LAUNCHPAD_DISCOUNT_PRICE)} coins/unit")
        embed = discord.Embed(title="🚀 Launchpad queue", description="\n".join(lines), color=discord.Color.green())
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="buy", description=f"Buy a queued coin at its discount price ({MIN_TRADE_COINS:,}-{MAX_TRADE_COINS:,} coins)")
    @app_commands.describe(symbol="Which queued coin", amount="How many coins to spend")
    @app_commands.autocomplete(symbol=_queued_symbol_autocomplete)
    async def buy(
        self,
        interaction: discord.Interaction,
        symbol: str,
        amount: app_commands.Range[int, MIN_TRADE_COINS, MAX_TRADE_COINS],
    ):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await portfolio.launchpad_buy(redis_client, interaction.user.id, interaction.guild.id, symbol, amount)
        if result.outcome == "unknown_symbol":
            await interaction.followup.send(f"No queued coin called `{symbol}`.")
            return
        if result.outcome == "not_queued":
            await interaction.followup.send(f"`{symbol}` has already graduated off the launchpad — use `/meme buy` instead.")
            return
        if result.outcome == "insufficient_funds":
            await interaction.followup.send(f"You don't have {amount:,} coins to spend.")
            return
        await interaction.followup.send(
            f"🚀 Bought **{result.units:,.6f} {symbol}** at the launchpad price of "
            f"**{_format_price(result.price)}** coins each, for **{result.coins:,}** coins total."
        )


class MemeGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="meme", description="The volatile meme coin market")
        self.add_command(LaunchpadGroup())

    @app_commands.command(name="price", description="Check current meme coin/index prices")
    @app_commands.describe(symbol="Leave blank to see every live coin at once")
    @app_commands.autocomplete(symbol=_live_symbol_autocomplete)
    async def price(self, interaction: discord.Interaction, symbol: str = None):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        if symbol is not None:
            if symbol == INDEX_SYMBOL:
                p = await prices.get_index_price(redis_client)
                embed = discord.Embed(title=INDEX_NAME, description=f"**{_format_price(p)}**", color=discord.Color.purple())
                await interaction.followup.send(embed=embed)
                return
            coin = await lifecycle.load_coin(redis_client, symbol)
            if coin is None:
                await interaction.followup.send(f"No coin called `{symbol}`.")
                return
            p = await prices.get_coin_price(redis_client, symbol)
            move = await prices.get_last_move(redis_client, symbol)
            flag = " ⚠️ volatile" if prices.is_volatile(move) else ""
            embed = discord.Embed(
                title=coin.name,
                description=f"**{_format_price(p)}** coins ({move:+.1%} last tick){flag}",
                color=discord.Color.blurple(),
            )
            await interaction.followup.send(embed=embed)
            return

        roster = await lifecycle.get_live_roster(redis_client)
        if not roster:
            await interaction.followup.send("No live meme coins right now — check `/meme launchpad view`.")
            return
        lines = []
        for coin in roster:
            p = await prices.get_coin_price(redis_client, coin.symbol)
            move = await prices.get_last_move(redis_client, coin.symbol)
            flag = " ⚠️" if prices.is_volatile(move) else ""
            market_cap = prices.get_market_cap(coin, p)
            lines.append(f"**{coin.name}**{flag} — {_format_price(p)} coins ({move:+.1%}) _(market cap {market_cap:,.0f})_")
        index_price = await prices.get_index_price(redis_client)
        embed = discord.Embed(title="🐸 Meme coin prices", description="\n".join(lines), color=discord.Color.blurple())
        embed.add_field(name=INDEX_NAME, value=f"**{_format_price(index_price)}**", inline=False)
        embed.set_footer(text=f"Prices move every ~{PRICE_TICK_INTERVAL_SECONDS} sec and whenever someone trades. ⚠️ = moved 20%+ last tick (slippage fee applies).")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="buy", description=f"Buy a live meme coin with coins ({MIN_TRADE_COINS:,}-{MAX_TRADE_COINS:,})")
    @app_commands.describe(symbol="What to buy", amount="How many coins to spend", priority_gas="Pay extra to skip failure risk during high volatility")
    @app_commands.autocomplete(symbol=_live_symbol_autocomplete)
    async def buy(
        self,
        interaction: discord.Interaction,
        symbol: str,
        amount: app_commands.Range[int, MIN_TRADE_COINS, MAX_TRADE_COINS],
        priority_gas: bool = False,
    ):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await portfolio.buy(redis_client, interaction.user.id, interaction.guild.id, symbol, amount, priority_gas)
        if result.outcome == "unknown_symbol":
            await interaction.followup.send(f"No live coin called `{symbol}`.")
            return
        if result.outcome == "impact_limit":
            await interaction.followup.send(
                f"That would move the price too much. You can spend up to **{result.max_coins:,}** more coins on it this hour."
            )
            return
        if result.outcome == "not_live":
            await interaction.followup.send(f"`{symbol}` isn't live yet — check `/meme launchpad view`.")
            return
        if result.outcome == "insufficient_funds":
            await interaction.followup.send(f"You don't have {amount:,} coins to spend.")
            return
        if result.outcome == "network_congestion":
            await interaction.followup.send(NETWORK_CONGESTION_MESSAGE)
            return

        fee_note = f" (⚠️ {result.fee_coins:,} coin slippage fee taken)" if result.fee_coins else ""
        gas_note = " ⛽ priority gas used" if result.used_priority_gas else ""
        await interaction.followup.send(
            f"✅ Bought **{result.units:,.6f} {symbol}** at **{_format_price(result.price)}** coins each, "
            f"for **{result.coins:,}** coins total. Price: {_format_price(result.old_price)} → {_format_price(result.new_price)}.{fee_note}{gas_note}"
        )

        alert = price_impact.whale_alert(
            interaction.user.display_name, symbol, result.coins, result.old_price, result.new_price
        )
        if alert:
            await interaction.followup.send(alert, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sell", description="Sell a meme coin you hold back for coins")
    @app_commands.describe(symbol="What to sell", units="How many units to sell (selling more than you hold sells it all)", priority_gas="Pay extra to skip failure risk during high volatility")
    @app_commands.autocomplete(symbol=_live_symbol_autocomplete)
    async def sell(
        self,
        interaction: discord.Interaction,
        symbol: str,
        units: app_commands.Range[float, 0.000001, 1_000_000_000.0],
        priority_gas: bool = False,
    ):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await portfolio.sell(redis_client, interaction.user.id, interaction.guild.id, symbol, units, priority_gas)
        if result.outcome == "unknown_symbol":
            await interaction.followup.send(f"No coin called `{symbol}`.")
            return
        if result.outcome == "not_live":
            await interaction.followup.send(f"`{symbol}` is still in the launchpad queue — nothing to sell yet.")
            return
        if result.outcome == "no_holdings":
            await interaction.followup.send(f"You don't hold any {symbol} to sell.")
            return
        if result.outcome == "honeypot":
            await interaction.followup.send(f"🍯 `{symbol}` won't let you sell. This looks like a honeypot.")
            return
        if result.outcome == "network_congestion":
            await interaction.followup.send(NETWORK_CONGESTION_MESSAGE)
            return
        if result.outcome == "impact_limit":
            await interaction.followup.send("You've already dumped as much of that as you can this hour. Try again next hour.")
            return
        limit_note = " You hit the hourly limit, so that's all you can sell for now." if result.limited else ""
        if result.coins <= 0:
            await interaction.followup.send(f"Sold **{result.units:,.6f} {symbol}**, but the treasury couldn't cover a payout right now.")
            return

        fee_note = f" (⚠️ {result.fee_coins:,} coin slippage fee taken)" if result.fee_coins else ""
        gas_note = " ⛽ priority gas used" if result.used_priority_gas else ""
        await interaction.followup.send(
            f"💰 Sold **{result.units:,.6f} {symbol}** at **{_format_price(result.price)}** coins each, "
            f"for **{result.coins:,}** coins. Price: {_format_price(result.old_price)} → {_format_price(result.new_price)}.{fee_note}{gas_note}{limit_note}"
        )

        alert = price_impact.whale_alert(
            interaction.user.display_name, symbol, int(result.units * result.price), result.old_price, result.new_price
        )
        if alert:
            await interaction.followup.send(alert, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="portfolio", description="See what meme coins you currently hold")
    async def portfolio_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        holdings = await portfolio.get_portfolio(redis_client, interaction.user.id)
        if not holdings:
            await interaction.followup.send("You don't hold any meme coins right now. Try `/meme buy` or `/meme launchpad buy`.")
            return

        lines = []
        total_value = 0.0
        for symbol, units in holdings.items():
            coin = await lifecycle.load_coin(redis_client, symbol)
            p = await prices.get_coin_price(redis_client, symbol) or 0.0
            value = units * p
            total_value += value
            status = {"queued": " (queued)", "dead": " 💀 (dead/delisted)"}.get(coin.state if coin else "", "")
            lines.append(f"**{symbol}**{status} — {units:,.6f} units @ {_format_price(p)} = **{value:,.2f}** coins")

        embed = discord.Embed(title=f"💼 {interaction.user.display_name}'s meme portfolio", description="\n".join(lines), color=discord.Color.gold())
        embed.set_footer(text=f"Total value: {total_value:,.2f} coins (current prices)")
        await interaction.followup.send(embed=embed)


_meme_group = MemeGroup()


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as crypto.commands."""
    tree.add_command(_meme_group)


async def start_background_tasks(client: discord.Client, logger: logging.Logger) -> None:
    """Call once from on_ready (wrapped in asyncio.create_task, held in
    main.py) -- same pattern as
    crypto.commands.start_background_tasks. Seeds the initial 5-coin
    roster on first-ever run, then every PRICE_TICK_INTERVAL_SECONDS:
    ticks every live coin's price (incl. risk mechanics), graduates any
    launchpad coin whose hour is up, and checks whether the monthly
    force-retirement is due."""
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        logger.warning("[meme] 'redis' package not installed -- meme coin trading disabled")
        return
    await lifecycle.seed_initial_roster(redis_client)
    while True:
        await asyncio.sleep(PRICE_TICK_INTERVAL_SECONDS)
        try:
            await prices.tick_all_live_coins(redis_client)
        except Exception:
            logger.exception("[meme] Price tick failed (non-fatal, retrying next interval)")
        try:
            graduated = await lifecycle.graduate_ready_queue_entries(redis_client)
            if graduated:
                await prices.rebase_divisor_after_roster_change(redis_client)
                logger.info("[meme] Graduated: %s", ", ".join(c.symbol for c in graduated))
        except Exception:
            logger.exception("[meme] Launchpad graduation check failed (non-fatal, retrying next interval)")
        try:
            reset = await lifecycle.maybe_monthly_reset(redis_client)
            if reset:
                await prices.rebase_divisor_after_roster_change(redis_client)
                logger.info("[meme] Monthly roster reset fired")
        except Exception:
            logger.exception("[meme] Monthly reset check failed (non-fatal, retrying next interval)")
