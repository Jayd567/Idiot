"""Slash commands for pets: /pet adopt, /pet status, /pet care, /pet
release (an app_commands.Group, nested under one /pet command in
Discord). Same shape as economy/commands.py: this is the only file in
pets/ that knows what a Discord interaction is.
"""
import logging
import time

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic  # reuses economy's Redis client, not a second connection
from idiot.features.economy.items import get_item, format_catalog, CATEGORY_PET, MICROCHIP
from . import care
from .config import PET_SPECIES

log = logging.getLogger("claude-bot")

_SPECIES_CHOICES = [
    app_commands.Choice(name=f"{species.emoji} {species.name} ({species.price:,} coins)", value=key)
    for key, species in PET_SPECIES.items()
]


def _format_seconds(total_seconds: int) -> str:
    hours, remainder = divmod(max(0, int(total_seconds)), 3600)
    minutes = remainder // 60
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


async def _require_redis(interaction: discord.Interaction):
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send(
            "Pets aren't set up on this bot right now (Redis isn't installed/configured)."
        )
    return redis_client


def _stat_bar(value: int) -> str:
    filled = round(value / 10)
    return "█" * filled + "░" * (10 - filled)


def _status_embed(user: discord.abc.User, record: care.PetRecord) -> discord.Embed:
    stats = care.compute_stats(record, time.time())
    species = record.species
    embed = discord.Embed(
        title=f"{species.emoji} {user.display_name}'s {species.name}",
        color=discord.Color.green() if min(stats.values()) >= 50 else discord.Color.orange() if min(stats.values()) > 0 else discord.Color.red(),
    )
    if species.maintenance_free:
        embed.description = "It's a rock. It doesn't need anything from you. It's doing great."
    else:
        embed.add_field(name="🍖 Hunger", value=f"{_stat_bar(stats['hunger'])} {stats['hunger']}/100", inline=False)
        embed.add_field(name="🛁 Cleanliness", value=f"{_stat_bar(stats['cleanliness'])} {stats['cleanliness']}/100", inline=False)
        embed.add_field(name="🎾 Happiness", value=f"{_stat_bar(stats['happiness'])} {stats['happiness']}/100", inline=False)
        if min(stats.values()) == 0:
            embed.set_footer(text="⚠️ Neglected for too long and it will run away (or worse). Use /pet care now.")
    if species.defense_chance > 0:
        avg = sum(stats.values()) / len(stats) if not species.maintenance_free else 100
        active = "active 🛡️" if avg >= 50 else "inactive (needs better care)"
        embed.add_field(
            name="Rob defense",
            value=f"{int(species.defense_chance * 100)}% passive chance to maul anyone who tries `/rob` on you — currently **{active}**.",
            inline=False,
        )
    return embed


class _CareButton(discord.ui.Button):
    def __init__(self, action: str, label: str, emoji: str, row: int):
        super().__init__(style=discord.ButtonStyle.primary, label=label, emoji=emoji, row=row)
        self.action = action

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_care(interaction, self.action)


class PetCareView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client):
        super().__init__(timeout=5 * 60)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.add_item(_CareButton("feed", "Feed", "🍖", row=0))
        self.add_item(_CareButton("wash", "Wash", "🛁", row=0))
        self.add_item(_CareButton("play", "Play", "🎾", row=0))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your pet.", ephemeral=True)
            return False
        return True

    async def handle_care(self, interaction: discord.Interaction, action: str) -> None:
        result = await care.perform_care(self.redis_client, self.owner_id, action)
        if result.outcome == "no_pet":
            await interaction.response.send_message("You don't have a pet right now. Try `/pet adopt`.", ephemeral=True)
            return
        if result.outcome == "no_maintenance_needed":
            await interaction.response.send_message("It's a rock. It doesn't need that.", ephemeral=True)
            return
        if result.outcome == "cooldown":
            await interaction.response.send_message(
                f"Already done today. Try again in {_format_seconds(result.cooldown_remaining_seconds)}.", ephemeral=True
            )
            return

        record, _departure_message = await care.get_pet(self.redis_client, self.owner_id)
        if record is None:
            await interaction.response.send_message("Something happened to your pet in the meantime.", ephemeral=True)
            return
        await interaction.response.edit_message(embed=_status_embed(interaction.user, record), view=self)


class PetGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="pet", description="Adopt and take care of a pet")

    # --- /pet adopt ----------------------------------------------------

    @app_commands.command(name="adopt", description="Buy a pet with your coins")
    @app_commands.describe(species="Which pet to adopt")
    @app_commands.choices(species=_SPECIES_CHOICES)
    async def adopt(self, interaction: discord.Interaction, species: app_commands.Choice[str]):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await care.adopt(redis_client, interaction.user.id, interaction.guild.id, species.value)
        if result.outcome == "already_have_pet":
            await interaction.followup.send(f"You already have a {result.species_label}. Take care of it (or `/pet release` it) first.")
            return
        if result.outcome == "insufficient_funds":
            await interaction.followup.send(f"You need {result.price:,} coins to adopt a {result.species_label}.")
            return
        pet_emoji = PET_SPECIES[species.value].emoji
        await interaction.followup.send(
            f"{pet_emoji} You adopted a **{result.species_label}** for **{result.price:,}** coins! "
            f"Use `/pet care` to feed, wash, and play with it — neglect it and it won't stick around."
        )

    # --- /pet status -----------------------------------------------------

    @app_commands.command(name="status", description="Check on your pet")
    async def status(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        record, departure_message = await care.get_pet(redis_client, interaction.user.id)
        if record is None:
            if departure_message:
                await interaction.followup.send(f"💔 {departure_message}")
            else:
                await interaction.followup.send("You don't have a pet right now. Try `/pet adopt`.")
            return
        await interaction.followup.send(embed=_status_embed(interaction.user, record))

    # --- /pet care -------------------------------------------------------

    @app_commands.command(name="care", description="Feed, wash, and play with your pet")
    async def care_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        record, departure_message = await care.get_pet(redis_client, interaction.user.id)
        if record is None:
            if departure_message:
                await interaction.followup.send(f"💔 {departure_message}")
            else:
                await interaction.followup.send("You don't have a pet right now. Try `/pet adopt`.")
            return
        if record.species.maintenance_free:
            await interaction.followup.send("🪨 It's a rock. It doesn't need feeding, washing, or playing with. It's fine.")
            return

        view = PetCareView(owner_id=interaction.user.id, redis_client=redis_client)
        await interaction.followup.send(embed=_status_embed(interaction.user, record), view=view)

    # --- /pet release ------------------------------------------------------

    @app_commands.command(name="release", description="Give up your current pet")
    async def release(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        released = await care.release(redis_client, interaction.user.id)
        if not released:
            await interaction.followup.send("You don't have a pet to release.")
            return
        await interaction.followup.send("You released your pet. It's for the best. Probably.")

    # --- /pet shop ---------------------------------------------------------

    @app_commands.command(name="shop", description="See pet supplies: collars, kibble, treats, and more")
    async def shop(self, interaction: discord.Interaction):
        await interaction.response.defer()
        # An embed, not plain content -- see economy/commands.py's
        # ShopGroup.catalog() for why: plain messages cap at 2000 chars,
        # and this list only grows as more pet items get added. Fixed
        # proactively here even though the pet-only list is still under
        # that limit today.
        embed = discord.Embed(
            title="🐾 Pet supplies",
            description=format_catalog(category=CATEGORY_PET),
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text="/shop buy <item_id> buys any of these. Consumables (Kibble, Water, Toys, Catnip, "
            "treats, Microchipping) are used with /pet use; Collar and Leash just need to be owned."
        )
        await interaction.followup.send(embed=embed)

    # --- /pet use ------------------------------------------------------------

    @app_commands.command(name="use", description="Use a pet item from your inventory")
    @app_commands.describe(item_id="Item id (see /pet shop)")
    async def use(self, interaction: discord.Interaction, item_id: str):
        item = get_item(item_id)
        if item is None or item.category != CATEGORY_PET:
            await interaction.response.send_message(f"Unknown pet item `{item_id}`. Check `/pet shop` for valid ids.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        if item_id == MICROCHIP:
            result = await care.use_microchip(redis_client, interaction.user.id)
            if result.outcome == "no_pet":
                await interaction.followup.send("You don't have a pet right now. Try `/pet adopt`.")
            elif result.outcome == "already_chipped":
                await interaction.followup.send("Your pet is already microchipped.")
            elif result.outcome == "not_owned":
                await interaction.followup.send(f"You don't own a {item.emoji} {item.name}.")
            else:
                await interaction.followup.send(f"💉 Chipped! Your pet can never run away or die of neglect now.")
            return

        result = await care.use_care_item(redis_client, interaction.user.id, item_id)
        if result.outcome == "unknown_item":
            await interaction.followup.send(f"{item.emoji} {item.name} isn't used this way -- own it, that's all it needs.")
        elif result.outcome == "no_pet":
            await interaction.followup.send("You don't have a pet right now. Try `/pet adopt`.")
        elif result.outcome == "wrong_species":
            await interaction.followup.send(f"{item.emoji} {item.name} doesn't work on your pet's species.")
        elif result.outcome == "not_owned":
            await interaction.followup.send(f"You don't own a {item.emoji} {item.name}.")
        else:
            extra = " (and topped off feeding too!)" if result.bonus_action else ""
            await interaction.followup.send(f"{item.emoji} Used a {item.name}{extra}. Your pet's all set on that front.")

    # --- /pet walk ---------------------------------------------------------

    @app_commands.command(name="walk", description="Take your pet for a walk (needs a Collar and a Leash)")
    async def walk(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await care.walk(redis_client, interaction.user.id)
        if result.outcome == "no_pet":
            await interaction.followup.send("You don't have a pet right now. Try `/pet adopt`.")
        elif result.outcome == "no_maintenance_needed":
            await interaction.followup.send("🪨 It's a rock. It doesn't go on walks.")
        elif result.outcome == "missing_gear":
            await interaction.followup.send("You need both a 🔗 Collar and a 🦮 Leash for this -- see `/pet shop`.")
        else:
            await interaction.followup.send("🦮 You took your pet for a nice walk. Happiness is fully topped off.")


_pet_group = PetGroup()


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as economy.commands,
    games.commands, gambling.commands, and crypto.commands."""
    tree.add_command(_pet_group)
