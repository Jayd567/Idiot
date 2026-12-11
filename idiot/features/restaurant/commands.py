"""Slash commands for fake fast-food ordering: /restaurant menu,
/restaurant order. Same shape as crypto/commands.py: the only file here
that knows what a Discord interaction is. Restaurants and items are fixed
at import time (unlike meme's dynamic roster), so both use static
@app_commands.choices() same as crypto's symbol picker.
"""
import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic
from . import orders
from .config import RESTAURANT_MENUS

_RESTAURANT_CHOICES = [app_commands.Choice(name=name, value=name) for name in RESTAURANT_MENUS]

# 27 unique items across all 7 menus exceeds Discord's 25-entry cap on a
# static @app_commands.choices() list, so `item` uses autocomplete
# instead, filtered by whatever `restaurant` the user already picked (via
# interaction.namespace) -- also better UX than a flat 27-item dropdown
# that doesn't care which restaurant you're ordering from.
async def _item_autocomplete(interaction: discord.Interaction, current: str):
    restaurant = getattr(interaction.namespace, "restaurant", None)
    if restaurant and restaurant in RESTAURANT_MENUS:
        candidates = list(RESTAURANT_MENUS[restaurant].keys())
    else:
        candidates = sorted({item for menu in RESTAURANT_MENUS.values() for item in menu})
    matches = [name for name in candidates if current.lower() in name.lower()]
    return [app_commands.Choice(name=name, value=name) for name in matches[:25]]


async def _require_redis(interaction: discord.Interaction):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send(
            "Ordering food isn't set up on this bot right now (Redis isn't installed/configured)."
        )
    return redis_client


class RestaurantGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="restaurant", description="Order fast food (careful with the boneless wings)")

    @app_commands.command(name="menu", description="See a restaurant's menu, or all of them")
    @app_commands.describe(restaurant="Leave blank to see every menu at once")
    @app_commands.choices(restaurant=_RESTAURANT_CHOICES)
    async def menu(self, interaction: discord.Interaction, restaurant: app_commands.Choice[str] = None):
        await interaction.response.defer()

        if restaurant is not None:
            items = RESTAURANT_MENUS[restaurant.value]
            lines = [f"**{item}** — {price:,} coins" for item, price in items.items()]
            embed = discord.Embed(title=f"🍗 {restaurant.value} menu", description="\n".join(lines), color=discord.Color.orange())
            await interaction.followup.send(embed=embed)
            return

        embed = discord.Embed(title="🍗 Every menu", color=discord.Color.orange())
        for name, items in RESTAURANT_MENUS.items():
            lines = [f"{item} — {price:,}" for item, price in items.items()]
            embed.add_field(name=name, value="\n".join(lines), inline=True)
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="order", description="Order food from a restaurant")
    @app_commands.describe(restaurant="Where to order from", item="What to order")
    @app_commands.choices(restaurant=_RESTAURANT_CHOICES)
    @app_commands.autocomplete(item=_item_autocomplete)
    async def order(
        self,
        interaction: discord.Interaction,
        restaurant: app_commands.Choice[str],
        item: str,
    ):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await orders.place_order(redis_client, interaction.user.id, interaction.guild.id, restaurant.value, item)

        if result.outcome == "unknown_item":
            await interaction.followup.send(f"That's not on the menu at {restaurant.value}.")
            return
        if result.outcome == "insufficient_funds":
            await interaction.followup.send(f"You don't have {result.price:,} coins for that.")
            return
        if result.outcome == "choked":
            await interaction.followup.send(
                f"🦴 You bite into a bone hidden in your '{result.item}' and start choking. "
                f"Rushed to the hospital — the bill comes to **{result.bill:,}** coins."
            )
            return
        buff_suffix = ""
        if result.buff_kind == "gambling":
            minutes = result.buff_duration_seconds // 60
            buff_suffix = f" 🍀 Feeling lucky — your next gambling wins pay a little more for **{minutes} min**."
        elif result.buff_kind == "energy":
            minutes = result.buff_duration_seconds // 60
            buff_suffix = f" ⚡ Energized — your next `/work`/`/beg`/`/crime`/mini-game payouts pay a little more for **{minutes} min**."

        if result.outcome == "free_meal":
            await interaction.followup.send(
                f"You order a **{result.item}** from **{result.restaurant}** for **{result.price:,}** coins... "
                f"but it's comped — **{result.refund:,}** coins refunded!{buff_suffix}"
            )
            return
        await interaction.followup.send(
            f"You order a **{result.item}** from **{result.restaurant}** for **{result.price:,}** coins. Enjoy.{buff_suffix}"
        )


_restaurant_group = RestaurantGroup()


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as crypto.commands. No
    start_background_tasks -- this package has no background state to
    tick, every order resolves instantly."""
    tree.add_command(_restaurant_group)
