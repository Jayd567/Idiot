"""/fish, /keepnet, /fishopedia and /tacklebox."""
import time
import unicodedata

import discord
from discord import app_commands

from idiot import settings
from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import inventory
from idiot.features.economy.items import BAIT_WORMS, get_item

from . import data, store
from .store import BAIT_PACKS, Refused
from .views import CatchView, KeepnetView, card_embed, catch_embed, progress_embed, weight_text

_WATERS = [app_commands.Choice(name="Freshwater", value="fresh"), app_commands.Choice(name="Saltwater", value="salt")]
_BAITS = [app_commands.Choice(name=get_item(BAIT_WORMS).name, value=BAIT_WORMS)]
_PACKS = [app_commands.Choice(name=f"{size} for {price} coins", value=size) for size, price in BAIT_PACKS.items()]


async def _open(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return None
    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Fishing isn't set up on this bot right now (Redis isn't installed/configured).")
    return redis_client


def _plain(text: str) -> str:
    """Lowercase without accents, for matching what people type."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(ch))


def _seasonal_biting(water: str, season: str) -> int:
    return sum(1 for fish in data.by_water(water) if season in fish.seasons)


@app_commands.command(name="fish", description="Cast a line (needs a Fishing Rod and bait)")
@app_commands.describe(water="Where to fish")
@app_commands.choices(water=_WATERS)
async def fish_cmd(interaction: discord.Interaction, water: app_commands.Choice[str]):
    redis_client = await _open(interaction)
    if redis_client is None:
        return
    hemisphere = settings.guild_get(interaction.guild.id, "fishing_hemisphere")
    try:
        result = await store.cast(redis_client, interaction.user.id, interaction.guild.id, water.value, hemisphere,
                                  time.time())
    except Refused as refused:
        await interaction.followup.send(str(refused))
        return
    bait_left = (await inventory.get_inventory(redis_client, interaction.user.id)).get(BAIT_WORMS, 0)
    embed = catch_embed(result, bait_left, _seasonal_biting(water.value, result.season))
    if result.catch is None:
        await interaction.followup.send(embed=embed)
        return
    view = CatchView(redis_client, interaction.user.id, interaction.guild.id, result.catch_id)
    view.message = await interaction.followup.send(embed=embed, view=view)


@app_commands.command(name="keepnet", description="See and sell the fish you're holding")
async def keepnet_cmd(interaction: discord.Interaction):
    redis_client = await _open(interaction)
    if redis_client is None:
        return
    net = await store.keepnet(redis_client, interaction.user.id)
    if not net:
        await interaction.followup.send("Your keepnet is empty. Go `/fish`.")
        return
    best = sorted(net, key=lambda caught: caught["value"], reverse=True)[:15]
    lines = []
    for caught in best:
        name = data.FISH[caught["fish"]].name if caught["fish"] in data.FISH else caught["fish"]
        golden = "✨ " if caught["golden"] else ""
        lines.append(f"{golden}{caught['size']} {name} · {weight_text(caught['kg'])} · {caught['value']:,}")
    total = sum(caught["value"] for caught in net)
    more = f"\n…and {len(net) - len(best)} more" if len(net) > len(best) else ""
    embed = discord.Embed(title=f"🪣 Keepnet ({len(net)} fish, worth {total:,})",
                          description="\n".join(lines) + more, color=discord.Color.teal())
    view = KeepnetView(redis_client, interaction.user.id, interaction.guild.id)
    view.message = await interaction.followup.send(embed=embed, view=view)


async def fish_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    wanted = _plain(current.strip())
    matches = [fish for fish in data.FISH.values()
               if not wanted or wanted in _plain(fish.name) or wanted in _plain(fish.scientific)]
    caught = set()
    redis_client = await economy_atomic.get_redis()
    if redis_client is not None:
        caught = set(await store.dex(redis_client, interaction.user.id))
    matches.sort(key=lambda fish: (fish.id not in caught, not _plain(fish.name).startswith(wanted), fish.name))
    return [app_commands.Choice(name=fish.name[:100], value=fish.id) for fish in matches[:25]]


@app_commands.command(name="fishopedia", description="Your fish collection, or one fish's card")
@app_commands.describe(fish="Look up one fish")
@app_commands.autocomplete(fish=fish_autocomplete)
async def fishopedia_cmd(interaction: discord.Interaction, fish: str | None = None):
    redis_client = await _open(interaction)
    if redis_client is None:
        return
    entries = await store.dex(redis_client, interaction.user.id)
    if fish is None:
        await interaction.followup.send(embed=progress_embed(entries))
        return
    found = data.FISH.get(fish) or next((f for f in data.FISH.values() if _plain(f.name) == _plain(fish)), None)
    if found is None:
        await interaction.followup.send("No fish by that name. Pick one from the suggestions.")
        return
    await interaction.followup.send(embed=card_embed(found, entries.get(found.id)))


class TackleboxGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="tacklebox", description="Bait and tackle for /fish")

    @app_commands.command(name="buy", description="Buy a pack of bait")
    @app_commands.choices(bait=_BAITS, pack=_PACKS)
    async def buy(self, interaction: discord.Interaction, bait: app_commands.Choice[str], pack: app_commands.Choice[int]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            owned = await store.buy_bait(redis_client, interaction.user.id, pack.value, bait.value)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        item = get_item(bait.value)
        await interaction.followup.send(f"{item.emoji} Bought {pack.value} {item.name}. You have {owned} now.")


_tacklebox_group = TackleboxGroup()


def register(tree: app_commands.CommandTree) -> None:
    tree.add_command(fish_cmd)
    tree.add_command(keepnet_cmd)
    tree.add_command(fishopedia_cmd)
    tree.add_command(_tacklebox_group)
