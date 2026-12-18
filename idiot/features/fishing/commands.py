"""/fish, /keepnet, /fishopedia, /tacklebox, /showcase, /trophies and /fishtop."""
import time
import unicodedata

import discord
from discord import app_commands

from idiot import settings
from idiot.config import MEMBERS_INTENT
from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import inventory
from idiot.features.economy.items import get_item

from . import boards, data, rules, store, trophies
from .store import BAIT_PACKS, Refused
from .views import (BottleView, CatchView, KeepnetView, ReportButton, board_embed, bottle_embed, card_embed, catch_embed,
                    progress_embed, showcase_embed, tackle_text, trophy_list_embed, trophy_pages, unlock_lines,
                    weight_text, with_unlocks)

_WATERS = [app_commands.Choice(name=label, value=water) for water, (label, _) in data.WATERS.items()]
_TACKLE_ITEMS = [
    app_commands.Choice(name=f"{get_item(item_id).name} ({get_item(item_id).price:,} coins)", value=item_id)
    for item_id in (*rules.HOOK_ITEMS.values(), *rules.BOBBER_ITEMS.values())
] + [app_commands.Choice(name=f"{get_item(item_id).name} (bait)", value=item_id) for item_id in rules.BAIT_ITEMS.values()]
_EQUIP_PIECES = (
    [app_commands.Choice(name=get_item(item_id).name, value=f"hook:{name}") for name, item_id in rules.HOOK_ITEMS.items()]
    + [app_commands.Choice(name="No bobber", value="bobber:none")]
    + [app_commands.Choice(name=get_item(item_id).name, value=f"bobber:{name}")
       for name, item_id in rules.BOBBER_ITEMS.items()]
    + [app_commands.Choice(name=get_item(item_id).name, value=f"bait:{name}") for name, item_id in rules.BAIT_ITEMS.items()]
)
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


async def _has_aquarium(redis_client, user_id: int) -> bool:
    try:
        from idiot.features.housing import store as housing_store
    except Exception:
        return False
    return await housing_store.has_aquarium(redis_client, user_id)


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
    bait = get_item(rules.BAIT_ITEMS[(await store.tackle(redis_client, interaction.user.id)).bait])
    bait_left = (await inventory.get_inventory(redis_client, interaction.user.id)).get(bait.id, 0)
    if result.bottle:
        await _send_bottle(interaction, redis_client, result, bait_left, bait)
        return
    embed = with_unlocks(catch_embed(result, bait_left, _seasonal_biting(water.value, result.season), bait),
                         result.trophies)
    if result.new_waters:
        opened = "\n".join(f"🗺️ New water unlocked: {data.WATERS[w][0]}! Try /fish water:{data.WATERS[w][0]}."
                           for w in result.new_waters)
        embed.description = f"{embed.description}\n{opened}"
    if result.catch is None:
        await interaction.followup.send(embed=embed)
        return
    view = CatchView(redis_client, interaction.user.id, interaction.guild.id, result.catch_id,
                     aquarium=await _has_aquarium(redis_client, interaction.user.id))
    view.message = await interaction.followup.send(embed=embed, view=view)


async def _send_bottle(interaction: discord.Interaction, redis_client, result: store.CastResult, bait_left: int,
                       bait) -> None:
    embed = with_unlocks(bottle_embed(result, bait_left, bait), result.trophies)
    note = result.bottle["note"]
    if note:
        view = discord.ui.View(timeout=None)
        view.add_item(ReportButton(interaction.guild.id, note["id"]))
        await interaction.followup.send(embed=embed, view=view)
        return
    view = BottleView(redis_client, interaction.user.id, interaction.guild.id, result.bottle["id"])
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
    return (app_commands.Choice(name=fish.name[:100], value=fish.id) for fish in matches[:25])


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

    @app_commands.command(name="view", description="What's on your line and in your tacklebox")
    async def view(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        on_line = await store.tackle(redis_client, interaction.user.id)
        owned = await inventory.get_inventory(redis_client, interaction.user.id)
        embed = discord.Embed(title="🧰 Tacklebox", description=f"On the line: **{tackle_text(on_line)}**",
                              color=discord.Color.teal())
        for title, pieces in (("Hooks", rules.HOOK_ITEMS), ("Bobbers", rules.BOBBER_ITEMS)):
            have = [get_item(item_id).name for item_id in pieces.values() if owned.get(item_id, 0)]
            embed.add_field(name=title, value=", ".join(have) or "None yet")
        bait = [f"{get_item(item_id).emoji} {get_item(item_id).name} ×{owned[item_id]}"
                for item_id in rules.BAIT_ITEMS.values() if owned.get(item_id, 0)]
        embed.add_field(name="Bait", value="\n".join(bait) or "None", inline=False)
        embed.set_footer(text="Each fish bites best on one setup. Its Fish O' Pedia card shows it once you've caught one.")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="buy", description="Buy a hook, a bobber or a pack of bait")
    @app_commands.describe(item="What to buy", pack="How much bait (bait only)")
    @app_commands.choices(item=_TACKLE_ITEMS, pack=_PACKS)
    async def buy(self, interaction: discord.Interaction, item: app_commands.Choice[str],
                  pack: app_commands.Choice[int] | None = None):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        bought = get_item(item.value)
        try:
            if item.value in rules.BAIT_ITEMS.values():
                if pack is None:
                    await interaction.followup.send("Pick a pack size: 10, 25 or 50.")
                    return
                owned = await store.buy_bait(redis_client, interaction.user.id, pack.value, item.value)
                text = f"{bought.emoji} Bought {pack.value} {bought.name}. You have {owned} now."
            else:
                earned = await store.buy_tackle(redis_client, interaction.user.id, item.value)
                text = f"{bought.emoji} Bought a {bought.name} for {bought.price:,} coins."
                if earned:
                    text += f"\n{unlock_lines(earned)}"
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await boards.refresh(redis_client, interaction.guild.id, interaction.user.id)
        on_line = await store.tackle(redis_client, interaction.user.id)
        await interaction.followup.send(f"{text}\nOn the line: **{tackle_text(on_line)}**")

    @app_commands.command(name="equip", description="Put a hook, bobber or bait on your line")
    @app_commands.describe(piece="What to put on")
    @app_commands.choices(piece=_EQUIP_PIECES)
    async def equip(self, interaction: discord.Interaction, piece: app_commands.Choice[str]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        slot, value = piece.value.split(":", 1)
        try:
            on_line = await store.equip(redis_client, interaction.user.id, slot, value)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(f"On the line: **{tackle_text(on_line)}**")


_tacklebox_group = TackleboxGroup()


@app_commands.command(name="showcase", description="Show off your fishing trophies, or see someone else's")
@app_commands.describe(user="Whose showcase to see")
async def showcase_cmd(interaction: discord.Interaction, user: discord.User | None = None):
    redis_client = await _open(interaction)
    if redis_client is None:
        return
    who = user or interaction.user
    earned = await store.earned_ids(redis_client, who.id)
    if not earned:
        hint = " Go `/fish`." if who.id == interaction.user.id else ""
        await interaction.followup.send(f"{_plain(who.display_name)} hasn't earned any fishing trophies yet.{hint}")
        return
    pinned = [trophies.BY_ID[i] for i in await store.pins(redis_client, who.id) if i in earned]
    shelf = pinned or trophies.hardest_first(earned)[:store.SHOWCASE_SIZE]
    progress = await store.snapshot(redis_client, who.id)
    found = [fid for fid in progress.dex if fid in data.FISH]
    golden = sum(1 for fid in found if progress.dex[fid]["golden"])
    buddies = await store.buddies(redis_client, who.id)
    await interaction.followup.send(embed=showcase_embed(who.display_name, shelf, len(earned), len(found), golden,
                                                         buddies))


async def _earned_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    earned = await store.earned_ids(redis_client, interaction.user.id)
    return _trophy_choices((t for t in trophies.TROPHIES if t.id in earned), current)


async def _pinned_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    pinned = await store.pins(redis_client, interaction.user.id)
    return _trophy_choices((trophies.BY_ID[i] for i in pinned if i in trophies.BY_ID), current)


def _trophy_choices(pool, current: str) -> list[app_commands.Choice[str]]:
    needle = current.casefold().strip()
    return [app_commands.Choice(name=f"{t.name} ({t.tier.title()})", value=t.id)
            for t in pool if needle in t.name.casefold()][:25]


class TrophiesGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="trophies", description="Your fishing trophies")

    @app_commands.command(name="list", description="Every fishing trophy and how close you are")
    @app_commands.describe(page="Which page")
    async def list_(self, interaction: discord.Interaction, page: app_commands.Range[int, 1, trophy_pages()] = 1):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        earned = await store.earned_ids(redis_client, interaction.user.id)
        progress = await store.snapshot(redis_client, interaction.user.id)
        await interaction.followup.send(embed=trophy_list_embed(progress, earned, min(page, trophy_pages())))

    @app_commands.command(name="pin", description="Put a trophy on your showcase (up to 5)")
    @app_commands.describe(trophy="One of your trophies")
    @app_commands.autocomplete(trophy=_earned_autocomplete)
    async def pin(self, interaction: discord.Interaction, trophy: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.pin(redis_client, interaction.user.id, trophy)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        shelf = await store.pins(redis_client, interaction.user.id)
        names = ", ".join(trophies.BY_ID[i].name for i in shelf if i in trophies.BY_ID)
        await interaction.followup.send(f"Pinned **{trophies.BY_ID[trophy].name}**. Your showcase: {names}.")

    @app_commands.command(name="unpin", description="Take a trophy off your showcase")
    @app_commands.describe(trophy="A pinned trophy")
    @app_commands.autocomplete(trophy=_pinned_autocomplete)
    async def unpin(self, interaction: discord.Interaction, trophy: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.unpin(redis_client, interaction.user.id, trophy)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        name = trophies.BY_ID[trophy].name if trophy in trophies.BY_ID else "That trophy"
        await interaction.followup.send(f"Took **{name}** off your showcase.")


_trophies_group = TrophiesGroup()

_BOARD_CHOICES = [app_commands.Choice(name=label, value=board) for board, (label, _) in boards.BOARDS.items()]
_BOARD_SHOWN = 10


@app_commands.command(name="fishtop", description="This server's best fishers")
@app_commands.describe(board="What to rank by")
@app_commands.choices(board=_BOARD_CHOICES)
async def fishtop_cmd(interaction: discord.Interaction, board: app_commands.Choice[str] | None = None):
    redis_client = await _open(interaction)
    if redis_client is None:
        return
    board_id = board.value if board else "species"
    guild = interaction.guild
    rows = []
    for user_id, score in await boards.top(redis_client, guild.id, board_id, limit=_BOARD_SHOWN * 5):
        if MEMBERS_INTENT and guild.get_member(user_id) is None:
            await boards.drop(redis_client, guild.id, user_id)  # left the server
            continue
        if len(rows) < _BOARD_SHOWN:
            rows.append((len(rows) + 1, f"<@{user_id}> — {await _board_score(redis_client, board_id, user_id, score)}"))
    if not rows:
        await interaction.followup.send("Nobody here has fished yet. Be the first with `/fish`.")
        return
    place, size = await boards.rank(redis_client, guild.id, board_id, interaction.user.id)
    you = f"You're #{place} of {size}" if place else "You're not on this board yet. Go /fish."
    await interaction.followup.send(embed=board_embed(board_id, rows, you),
                                    allowed_mentions=discord.AllowedMentions.none())


async def _board_score(redis_client, board_id: str, user_id: int, score: float) -> str:
    if board_id != "heaviest":
        return f"**{int(score):,}**"
    progress = await store.snapshot(redis_client, user_id)
    heaviest = max(progress.dex, key=lambda fid: progress.dex[fid]["record_kg"], default=None)
    name = data.FISH[heaviest].name if heaviest in data.FISH else "a fish"
    return f"**{weight_text(score)}** {name}"


def register(tree: app_commands.CommandTree) -> None:
    tree.add_command(fish_cmd)
    tree.add_command(keepnet_cmd)
    tree.add_command(fishopedia_cmd)
    tree.add_command(_tacklebox_group)
    tree.add_command(showcase_cmd)
    tree.add_command(_trophies_group)
    tree.add_command(fishtop_cmd)
