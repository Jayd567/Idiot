"""Embeds and buttons for /fish, /keepnet, /fishopedia and /tacklebox."""
import logging
import time

import discord

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy.items import Item
from idiot.moderation import engine

from . import bottles, trophies
from .config import NOTE_MAX

log = logging.getLogger("claude-bot")

from . import data, rules, store
from .data import Fish

SEASON_EMOJI = {"spring": "🌱", "summer": "☀️", "autumn": "🍂", "winter": "❄️"}
WATER_TEXT = {"fresh": "Freshwater", "salt": "Saltwater", "both": "Fresh & salt water"}
RARITY_COLOR = {
    "common": discord.Color.light_grey(), "uncommon": discord.Color.green(), "rare": discord.Color.blue(),
    "epic": discord.Color.purple(), "legendary": discord.Color.orange(),
}


def weight_text(kg: float) -> str:
    if kg < 0.01:
        return f"{kg * 1000:.1f} g"
    return f"{kg * 1000:,.0f} g" if kg < 1 else f"{kg:,.1f} kg"


def seasons_text(fish: Fish) -> str:
    if not fish.seasons:
        return "All year"
    return ", ".join(f"{SEASON_EMOJI[s]} {s.title()}" for s in fish.seasons)


def tackle_text(tackle: Fish | rules.Tackle) -> str:
    hook = f"{tackle.hook.title()} hook" if tackle.hook else "No hook"
    bobber = {"none": "No bobber", "float": "Float", "slip": "Slip bobber", "sinker": "Sinker"}[tackle.bobber]
    return f"{hook} · {bobber} · {tackle.bait.title()}"


def unlock_lines(earned: list) -> str:
    return "\n".join(f"🏆 New trophy: {trophy.name}" for trophy in earned)


def with_unlocks(embed: discord.Embed, earned: list) -> discord.Embed:
    if earned:
        embed.description = f"{embed.description or ''}\n\n{unlock_lines(earned)}".strip()
    return embed


def _trophy_line(trophy) -> str:
    return f"{trophy.emoji} **{trophy.name}** {trophies.TIER_EMOJI[trophy.tier]}"


def showcase_embed(user_name: str, pinned: list, earned_count: int, dex_count: int,
                   golden_species: int) -> discord.Embed:
    lines = [_trophy_line(trophy) for trophy in pinned]
    lines += ["", f"📖 Fish O' Pedia {dex_count:,} / {len(data.FISH):,} · ✨ {golden_species:,} golden species"]
    embed = discord.Embed(title=f"🏆 {user_name}'s showcase", description="\n".join(lines),
                          color=discord.Color.gold())
    embed.set_footer(text=f"{earned_count} / {len(trophies.TROPHIES)} trophies · Pin yours with /trophies pin")
    return embed


TROPHIES_PER_PAGE = 10


def trophy_pages() -> int:
    return -(-len(trophies.TROPHIES) // TROPHIES_PER_PAGE)


def trophy_list_embed(p: trophies.Progress, earned: set[str], page: int) -> discord.Embed:
    page = max(1, min(page, trophy_pages()))
    start = (page - 1) * TROPHIES_PER_PAGE
    lines = []
    for trophy in trophies.TROPHIES[start:start + TROPHIES_PER_PAGE]:
        if trophy.id in earned:
            lines.append(f"✅ {_trophy_line(trophy)}\n-# {trophies.how(trophy)}")
            continue
        have, goal = trophies.progress(trophy, p)
        count = f" · {have:,} / {goal:,}" if goal > 1 else ""
        lines.append(f"🔒 {trophy.emoji} {trophy.name} {trophies.TIER_EMOJI[trophy.tier]}\n"
                     f"-# {trophies.how(trophy)}{count}")
    embed = discord.Embed(title=f"🏆 Fishing trophies · {len(earned)} / {len(trophies.TROPHIES)}",
                          description="\n".join(lines), color=discord.Color.gold())
    embed.set_footer(text=f"Page {page} / {trophy_pages()} · 🥉 Bronze 🥈 Silver 🥇 Gold 💎 Platinum")
    return embed


def bottle_embed(result: store.CastResult, bait_left: int, bait: Item) -> discord.Embed:
    note = result.bottle["note"]
    if note:
        quoted = "\n".join(f"> {line}" for line in note["text"].splitlines())
        embed = discord.Embed(title="🍾 A message in a bottle", color=discord.Color.teal(),
                              description=f"{quoted}\n-# Written by someone in this server.")
    else:
        embed = discord.Embed(title="🍾 An empty bottle", color=discord.Color.dark_teal(),
                              description="Write a note and toss it back. Someone in this server might find it.")
    embed.set_footer(text=f"{SEASON_EMOJI[result.season]} {result.season.title()} · "
                          f"{bait.emoji} {bait_left} {bait.name} left")
    return embed


def catch_embed(result: store.CastResult, bait_left: int, biting: int, bait: Item) -> discord.Embed:
    footer = (f"{SEASON_EMOJI[result.season]} {result.season.title()} · {biting} seasonal fish biting · "
              f"{bait.emoji} {bait_left} {bait.name} left")
    if result.catch is None:
        embed = discord.Embed(title="🎣 Nothing's biting", color=discord.Color.dark_grey(),
                              description="The fish have seen a lot of hooks this hour and are keeping their distance.")
        embed.set_footer(text=footer)
        return embed
    catch = result.catch
    fish = data.FISH[catch.fish_id]
    golden = "✨ GOLDEN " if catch.golden else ""
    embed = discord.Embed(
        title=f"🎣 You caught a {catch.size} {golden}{fish.name}!",
        color=discord.Color.gold() if catch.golden else RARITY_COLOR[fish.rarity],
    )
    lines = [f"{fish.rarity.title()} · {WATER_TEXT[fish.water]} · {weight_text(catch.kg)} · worth **{catch.value:,}** coins"]
    if result.new_fish:
        bonus = f" (+{result.bonus} coins)" if result.bonus else ""
        lines.append(f"🆕 **NEW FISH FOUND**, added to the Fish O' Pedia ({result.dex_count:,} / {len(data.FISH):,}){bonus}")
    if result.new_golden:
        lines.append("✨ **NEW GOLDEN FISH**, marked in your Fish O' Pedia")
    if result.old_record is not None:
        lines.append(f"🏆 New personal record! {weight_text(catch.kg)} (was {weight_text(result.old_record)})")
    embed.description = "\n".join(lines)
    embed.set_footer(text=footer)
    return embed


def card_embed(fish: Fish, entry: dict | None) -> discord.Embed:
    if entry is None:
        embed = discord.Embed(title="🐟 ??? Not found yet", color=discord.Color.dark_grey())
        embed.description = (f"{fish.rarity.title()} · {WATER_TEXT[fish.water]} · {seasons_text(fish)}"
                             f" · Likes {fish.bait}")
        return embed
    golden = " ✨" if entry["golden"] else ""
    embed = discord.Embed(title=f"🐟 {fish.name}{golden}", url=fish.wiki_url or None, color=RARITY_COLOR[fish.rarity])
    scientific = f"*{fish.scientific}*" + (" (a group of species)" if fish.group else "")
    embed.description = (
        f"{scientific}\n{fish.rarity.title()} · {WATER_TEXT[fish.water]} · {seasons_text(fish)}\n\n{fish.fact}"
    )
    embed.add_field(name="Caught", value=f"{entry['caught']:,}")
    embed.add_field(name="Golden", value=f"{entry['golden']:,}")
    embed.add_field(name="Record", value=weight_text(entry["record_kg"]))
    embed.add_field(name="Best tackle", value=tackle_text(fish), inline=False)
    embed.set_footer(text="From Wikipedia (CC BY-SA 4.0) and GBIF.org")
    return embed


def progress_embed(entries: dict[str, dict]) -> discord.Embed:
    found = [fid for fid in entries if fid in data.FISH]
    golden = sum(1 for fid in found if entries[fid]["golden"])
    lines = [f"**{len(found):,} / {len(data.FISH):,}** found · ✨ {golden:,} golden", ""]
    for water in ("fresh", "salt"):
        pool = data.by_water(water)
        mine = sum(1 for fish in pool if fish.id in entries)
        lines.append(f"{WATER_TEXT[water]}: {mine:,} / {len(pool):,}")
    by_rarity = {r: sum(1 for fid in found if data.FISH[fid].rarity == r) for r in rules.RARITIES}
    lines.append(" · ".join(f"{r.title()} {n}" for r, n in by_rarity.items()))
    lines.append("\nLook one up with `/fishopedia fish:<name>`.")
    return discord.Embed(title="📖 Fish O' Pedia", description="\n".join(lines), color=discord.Color.teal())


class _OwnerView(discord.ui.View):
    def __init__(self, redis_client, user_id: int, guild_id: int):
        super().__init__(timeout=300)
        self.redis_client = redis_client
        self.user_id = user_id
        self.guild_id = guild_id
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("That's not your catch.", ephemeral=True)
        return False

    def _close(self) -> None:
        for child in self.children:
            child.disabled = True
        self.stop()

    async def _sold(self, interaction: discord.Interaction, sold: store.SellResult, what: str) -> None:
        self._close()
        text = f"Sold {what} for **{sold.coins:,}** coins." if sold.coins else \
            "Couldn't sell right now: it's already sold, or the treasury/daily quota can't pay."
        if sold.trophies:
            text += f"\n{unlock_lines(sold.trophies)}"
        await interaction.response.edit_message(content=text, view=self)

    async def on_timeout(self) -> None:
        self._close()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class CatchView(_OwnerView):
    def __init__(self, redis_client, user_id: int, guild_id: int, catch_id: str):
        super().__init__(redis_client, user_id, guild_id)
        self.catch_id = catch_id

    @discord.ui.button(label="Sell", style=discord.ButtonStyle.success)
    async def sell(self, interaction: discord.Interaction, button: discord.ui.Button):
        sold = await store.sell(self.redis_client, self.user_id, self.guild_id, self.catch_id)
        await self._sold(interaction, sold, "it")

    @discord.ui.button(label="Sell all", style=discord.ButtonStyle.secondary)
    async def sell_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        sold = await store.sell(self.redis_client, self.user_id, self.guild_id, None)
        await self._sold(interaction, sold, "your keepnet")


class KeepnetView(_OwnerView):
    @discord.ui.button(label="Sell all", style=discord.ButtonStyle.success)
    async def sell_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        sold = await store.sell(self.redis_client, self.user_id, self.guild_id, None)
        await self._sold(interaction, sold, "your keepnet")


class NoteModal(discord.ui.Modal, title="Write a note"):
    note = discord.ui.TextInput(label="Your note", style=discord.TextStyle.paragraph, max_length=NOTE_MAX,
                                placeholder="No links or @mentions. Whoever finds it won't see your name.")

    def __init__(self, bottle_view: "BottleView"):
        super().__init__()
        self.bottle_view = bottle_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        view = self.bottle_view
        try:
            await store.write_note(view.redis_client, view.guild_id, view.user_id, view.bottle_id,
                                   str(self.note.value), time.time())
        except store.Refused as refused:
            await interaction.response.send_message(f"{refused} The bottle's still yours if you want to try again.",
                                                    ephemeral=True)
            return
        await interaction.response.send_message("Tossed back in. Someone might fish it up.", ephemeral=True)
        view._close()
        if view.message is not None:
            try:
                await view.message.edit(view=view)
            except discord.HTTPException:
                pass


class BottleView(_OwnerView):
    def __init__(self, redis_client, user_id: int, guild_id: int, bottle_id: str):
        super().__init__(redis_client, user_id, guild_id)
        self.timeout = 600
        self.bottle_id = bottle_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("That's not your bottle.", ephemeral=True)
        return False

    @discord.ui.button(label="Write a note", style=discord.ButtonStyle.primary, emoji="✏️")
    async def write(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(NoteModal(self))


class ReportButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"^fishing-report:(?P<guild_id>[0-9]+):(?P<note_id>[0-9a-f]{10})$"):
    """On a found note. Matched by custom_id, so it still works after a restart."""

    def __init__(self, guild_id: int, note_id: str):
        super().__init__(discord.ui.Button(label="Report", style=discord.ButtonStyle.danger,
                                           custom_id=f"fishing-report:{guild_id}:{note_id}"))
        self.guild_id = guild_id
        self.note_id = note_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["guild_id"]), match["note_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        redis_client = await economy_atomic.get_redis()
        target = await bottles.report_target(redis_client, self.guild_id, self.note_id) if redis_client else None
        if target is None:
            await interaction.response.send_message("That note's already been reported.", ephemeral=True)
            return
        try:
            await engine.report_content(interaction.client, self.guild_id, target["author"], interaction.user,
                                        target["text"], "Message in a bottle")
        except Exception:
            log.exception("Couldn't report bottle note %s", self.note_id)
            await bottles.remember_found(redis_client, self.guild_id, target)
            await interaction.response.send_message("Couldn't send the report just now. Try again in a bit.",
                                                    ephemeral=True)
            return
        await interaction.response.send_message("Reported to the mods. Thanks.", ephemeral=True)

