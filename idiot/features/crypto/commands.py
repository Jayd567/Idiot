"""Slash commands for fake crypto/stock investing: /crypto price, /crypto graph,
/crypto buy, /crypto sell, /crypto portfolio (an app_commands.Group, so
they all show up nested under one /crypto command in Discord). Same
shape as economy/commands.py: this is the only file in crypto/ that
knows what a Discord interaction is.
"""
import asyncio
import logging

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic  # reuses economy's Redis client, not a second connection
from idiot.features.economy import price_impact
from . import graph, prices, portfolio
from .config import CRYPTO_COINS, INDEX_SYMBOL, INDEX_NAME, MIN_TRADE_COINS, MAX_TRADE_COINS, PRICE_TICK_INTERVAL_SECONDS

log = logging.getLogger("claude-bot")

_SYMBOL_CHOICES = [
    app_commands.Choice(name=coin.name, value=symbol) for symbol, coin in CRYPTO_COINS.items()
] + [app_commands.Choice(name=INDEX_NAME, value=INDEX_SYMBOL)]


def _display_name(symbol: str) -> str:
    if symbol == INDEX_SYMBOL:
        return INDEX_NAME
    coin = CRYPTO_COINS.get(symbol)
    return coin.name if coin else symbol


def _format_price(price: float) -> str:
    # Meme coins can sit well under a dollar-equivalent -- show more
    # decimals for cheap assets so a price doesn't just round to 0.00.
    return f"{price:,.4f}" if price < 10 else f"{price:,.2f}"


async def _require_redis(interaction: discord.Interaction):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send(
            "Crypto trading isn't set up on this bot right now (Redis isn't installed/configured)."
        )
    return redis_client


class CryptoGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="crypto", description="Fake crypto/stock investing")

    # --- /crypto price -----------------------------------------------------

    @app_commands.command(name="price", description="Check current crypto/index prices")
    @app_commands.describe(symbol="Leave blank to see every price at once")
    @app_commands.choices(symbol=_SYMBOL_CHOICES)
    async def price(self, interaction: discord.Interaction, symbol: app_commands.Choice[str] = None):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        await prices.ensure_initialized(redis_client)

        if symbol is not None:
            p = await prices.get_price(redis_client, symbol.value)
            embed = discord.Embed(
                title=f"{_display_name(symbol.value)}",
                description=f"**{_format_price(p)}** coins",
                color=discord.Color.blurple(),
            )
            await interaction.followup.send(embed=embed)
            return

        coin_prices = await prices.get_all_coin_prices(redis_client)
        index_price = await prices.get_index_price(redis_client)
        lines = []
        for coin_symbol, coin in CRYPTO_COINS.items():
            cp = coin_prices[coin_symbol]
            market_cap = prices.get_market_cap(coin_symbol, cp)
            lines.append(f"**{coin.name}** — {_format_price(cp)} coins _(market cap {market_cap:,.0f})_")
        embed = discord.Embed(title="📈 Crypto prices", description="\n".join(lines), color=discord.Color.blurple())
        embed.add_field(name=INDEX_NAME, value=f"**{_format_price(index_price)}**", inline=False)
        embed.set_footer(text=f"Prices move every ~{PRICE_TICK_INTERVAL_SECONDS // 60} min and whenever someone trades. S&P 500 = (sum of coin market caps) / divisor.")
        await interaction.followup.send(embed=embed)

    # --- /crypto graph -----------------------------------------------------

    @app_commands.command(name="graph", description="See a graph of a coin's (or the index's) recent prices")
    @app_commands.describe(symbol="What to graph")
    @app_commands.choices(symbol=_SYMBOL_CHOICES)
    async def graph_cmd(self, interaction: discord.Interaction, symbol: app_commands.Choice[str]):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        await prices.ensure_initialized(redis_client)

        history = await prices.get_history(redis_client, symbol.value)
        if len(history) < 2:
            await interaction.followup.send(
                f"Not enough price history to graph yet. Prices update every "
                f"~{PRICE_TICK_INTERVAL_SECONDS // 60} min, so try again soon."
            )
            return

        change = (history[-1] - history[0]) / history[0] * 100
        embed = discord.Embed(
            title=f"{'📈' if change >= 0 else '📉'} {_display_name(symbol.value)}",
            description=f"**{_format_price(history[-1])}** coins ({change:+,.2f}% over the last {len(history) - 1} updates)",
            color=discord.Color.green() if change >= 0 else discord.Color.red(),
        )
        embed.set_image(url=graph.build_chart_url(history, PRICE_TICK_INTERVAL_SECONDS))
        await interaction.followup.send(embed=embed)

    # --- /crypto buy ---------------------------------------------------------

    @app_commands.command(name="buy", description=f"Buy crypto/index with coins ({MIN_TRADE_COINS:,}-{MAX_TRADE_COINS:,})")
    @app_commands.describe(symbol="What to buy", amount="How many coins to spend")
    @app_commands.choices(symbol=_SYMBOL_CHOICES)
    async def buy(
        self,
        interaction: discord.Interaction,
        symbol: app_commands.Choice[str],
        amount: app_commands.Range[int, MIN_TRADE_COINS, MAX_TRADE_COINS],
    ):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        await prices.ensure_initialized(redis_client)

        result = await portfolio.buy(redis_client, interaction.user.id, interaction.guild.id, symbol.value, amount)
        if result.outcome == "impact_limit":
            await interaction.followup.send(
                f"That would move the price too much. You can spend up to **{result.max_coins:,}** more coins on it this hour."
            )
            return
        if result.outcome == "insufficient_funds":
            await interaction.followup.send(f"You don't have {amount:,} coins to spend.")
            return
        await interaction.followup.send(
            f"✅ Bought **{result.units:,.6f} {_display_name(symbol.value)}** at "
            f"**{_format_price(result.price)}** coins each, for **{result.coins:,}** coins total. Price: {_format_price(result.old_price)} → {_format_price(result.new_price)}."
        )

        alert = price_impact.whale_alert(
            interaction.user.display_name, _display_name(symbol.value), result.coins, result.old_price, result.new_price
        )
        if alert:
            await interaction.followup.send(alert, allowed_mentions=discord.AllowedMentions.none())

    # --- /crypto sell --------------------------------------------------------

    @app_commands.command(name="sell", description="Sell crypto/index you hold back for coins")
    @app_commands.describe(symbol="What to sell", units="How many units to sell (selling more than you hold sells it all)")
    @app_commands.choices(symbol=_SYMBOL_CHOICES)
    async def sell(
        self,
        interaction: discord.Interaction,
        symbol: app_commands.Choice[str],
        units: app_commands.Range[float, 0.000001, 1_000_000_000.0],
    ):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        await prices.ensure_initialized(redis_client)

        result = await portfolio.sell(redis_client, interaction.user.id, interaction.guild.id, symbol.value, units)
        if result.outcome == "no_holdings":
            await interaction.followup.send(f"You don't hold any {_display_name(symbol.value)} to sell.")
            return
        if result.outcome == "impact_limit":
            await interaction.followup.send("You've already dumped as much of that as you can this hour. Try again next hour.")
            return
        if result.outcome == "too_small":
            await interaction.followup.send(
                f"{result.units:,.6f} {_display_name(symbol.value)} is only worth about "
                f"**{result.units * result.price:,.4f}** coins, which is less than 1 coin. Nothing was sold, so you still have it."
            )
            return
        if result.outcome == "treasury_dry":
            await interaction.followup.send(
                "The global treasury is completely dry right now, so nothing was sold. You still have your coins. Try again later."
            )
            return
        limit_note = " You hit the hourly limit, so that's all you can sell for now." if result.limited else ""
        await interaction.followup.send(
            f"💰 Sold **{result.units:,.6f} {_display_name(symbol.value)}** at "
            f"**{_format_price(result.price)}** coins each, for **{result.coins:,}** coins. Price: {_format_price(result.old_price)} → {_format_price(result.new_price)}.{limit_note}"
        )

        alert = price_impact.whale_alert(
            interaction.user.display_name, _display_name(symbol.value), int(result.units * result.price), result.old_price, result.new_price
        )
        if alert:
            await interaction.followup.send(alert, allowed_mentions=discord.AllowedMentions.none())

    # --- /crypto portfolio -----------------------------------------------

    @app_commands.command(name="portfolio", description="See what crypto/index you currently hold")
    async def portfolio_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        await prices.ensure_initialized(redis_client)

        holdings = await portfolio.get_portfolio(redis_client, interaction.user.id)
        if not holdings:
            await interaction.followup.send("You don't hold any crypto or index units right now. Try `/crypto buy`.")
            return

        lines = []
        total_value = 0.0
        for symbol, units in holdings.items():
            p = await prices.get_price(redis_client, symbol)
            value = units * p
            total_value += value
            lines.append(f"**{_display_name(symbol)}** — {units:,.6f} units @ {_format_price(p)} = **{value:,.2f}** coins")

        embed = discord.Embed(title=f"💼 {interaction.user.display_name}'s portfolio", description="\n".join(lines), color=discord.Color.gold())
        embed.set_footer(text=f"Total value: {total_value:,.2f} coins (current prices)")
        await interaction.followup.send(embed=embed)


_crypto_group = CryptoGroup()
_tick_loop_started = False


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as economy.commands,
    games.commands, and gambling.commands."""
    tree.add_command(_crypto_group)


async def start_background_tasks(client: discord.Client, logger: logging.Logger) -> None:
    """Call once from on_ready (wrapped in asyncio.create_task, held in
    main.py) -- same pattern as
    economy.commands.start_background_tasks / vault_drops.start(). Seeds
    starting prices on the very first run ever, then random-walks every
    coin's price forever, every PRICE_TICK_INTERVAL_SECONDS."""
    global _tick_loop_started
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        logger.warning("[crypto] 'redis' package not installed -- crypto trading disabled")
        return
    await prices.ensure_initialized(redis_client)
    await prices.ensure_history_started(redis_client)
    # on_ready can fire again after a reconnect -- a second loop would tick
    # prices (and fill the graph history) twice as fast.
    if _tick_loop_started:
        return
    _tick_loop_started = True
    while True:
        await asyncio.sleep(PRICE_TICK_INTERVAL_SECONDS)
        try:
            await prices.tick_prices(redis_client)
        except Exception:
            logger.exception("[crypto] Price tick failed (non-fatal, retrying next interval)")
