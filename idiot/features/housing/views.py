"""Embeds and buttons for /house."""
import time
from collections.abc import Awaitable, Callable

import discord

from idiot.features.economy.items import get_item
from idiot.features.fishing import trophies

from . import rating, rules
from .market import Row
from .config import (CHORES, FLOORS, KITCHEN_LABELS, UPGRADES, LOCATIONS, SECURITY_LABELS, SHELF_SLOTS, SIZE_LABELS, STORAGE_SLOTS,
                     TANK_SIZE, WALLS)
from .store import House, Refused


def house_title(house: House) -> str:
    return f"🏠 {SIZE_LABELS[house.size]} House · {LOCATIONS[house.location][0]}"


def item_name(item_id: str) -> str:
    item = get_item(item_id)
    return item.name if item else item_id


def _hours(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3_600)
    return f"{hours}h {rest // 60}m" if hours else f"{rest // 60}m"


def maid_line(house: House, now: float) -> str:
    working, chore, change = rules.maid_state(house.maid_at, house.chores, now)
    if not working:
        return f"🤖 Robot Maid: charging, back to work in {_hours(change)}"
    if chore is None:
        return "🤖 Robot Maid: no chores set (/house maid)"
    return f"🤖 Robot Maid: {CHORES[chore].lower()} for another {_hours(change)}"


def maid_embed(house: House, now: float) -> discord.Embed:
    chores = "\n".join(f"{n}. {CHORES[c]}" for n, c in enumerate(house.chores, 1)) or "None yet."
    return discord.Embed(title="🤖 Robot Maid", color=discord.Color.light_grey(),
                         description=f"{maid_line(house, now)[2:]}\n\n**Chores**\n{chores}\n\n"
                                     f"She works 12 hours, then charges for 12, splitting her shift between "
                                     f"her chores.")


def mine_embed(owner_name: str, house: House, found: dict[str, int]) -> discord.Embed:
    from .mine import FINDS

    lines = [f"{f.emoji} {f.label} ×{found[f.label]}" if f.label in found else "❔ ???" for f in FINDS
             if f.label != "Just rock"]
    lines.append(f"\nThe hole is {house.hole} m deep. Older, rarer things are further down.")
    return discord.Embed(title=f"⛏️ {owner_name}'s mine finds", description="\n".join(lines),
                         color=discord.Color.dark_orange())


def house_embed(owner_name: str, house: House, own: bool, appraisal: tuple[int, int, int],
                now: float | None = None) -> discord.Embed:
    now = time.time() if now is None else now
    score, worth, sale = appraisal
    lines = [
        f"Value {worth:,} · Tax {rules.daily_tax(house.price):,}/day",
        f"Rating {rating.stars(score)} ({score}) · Sells for {sale:,}",
        f"Safe: {SIZE_LABELS[house.safe_size]} ({SECURITY_LABELS[house.safe_security]} security) "
        f"{house.safe_coins:,} / {house.safe_capacity:,}",
        f"Storage {len(house.storage)}/{STORAGE_SLOTS[house.size]} · Trophies {len(house.shelf)}/{SHELF_SLOTS}",
    ]
    extras = []
    if house.aquarium:
        extras.append(f"Aquarium {len(house.tank)}/{TANK_SIZE}")
    if house.kitchen:
        extras.append(f"{KITCHEN_LABELS[house.kitchen]} kitchen")
    extras += [UPGRADES[name][0] for name in ("greenhouse", "toolshed", "mine", "workbench", "maid")
               if name in house.upgrades]
    if extras:
        lines.append(" · ".join(extras))
    if house.hole:
        lines.append(f"🕳️ {house.hole} m hole in the yard")
    if "maid" in house.upgrades:
        lines.append(maid_line(house, now))
    if (house.floor, house.walls) != ("carpet", "drywall"):
        lines.append(f"{FLOORS[house.floor][0]} floors · {WALLS[house.walls][0]} walls")
    if own and house.safe_hot:
        lines.append(f"{house.safe_hot:,} of the safe is hot money")
    if house.locked:
        lines.append(f"🔒 Locked: {house.debt:,} property tax unpaid" + (" (/house paytax)" if own else ""))
    embed = discord.Embed(title=house_title(house), description="\n".join(lines), color=discord.Color.dark_gold())
    embed.set_author(name=f"{owner_name}'s house")
    if house.storage:
        embed.add_field(name="Storage", value="\n".join(
            f"{item_name(item_id)} ×{qty:,}" for item_id, qty in sorted(house.storage.items())), inline=True)
    if house.shelf:
        embed.add_field(name="Trophy shelf", value="\n".join(
            f"{trophies.BY_ID[t].emoji} {trophies.BY_ID[t].name}" for t in house.shelf if t in trophies.BY_ID),
            inline=True)
    return embed


def tank_embed(owner_name: str, house: House) -> discord.Embed:
    from idiot.features.fishing import data as fish_data

    lines = []
    for catch in house.tank:
        fish = fish_data.FISH.get(catch["fish"])
        name = fish.name if fish else catch["fish"]
        golden = "✨ Golden " if catch.get("golden") else ""
        rarity = f" ({fish.rarity})" if fish else ""
        lines.append(f"{golden}**{name}**{rarity} · {catch['size']} · {catch['kg']:g} kg")
    lines.append(f"\n{len(house.tank)}/{TANK_SIZE} fish. Rarer fish raise your house rating. "
                 f"Selling the house loses them for good.")
    return discord.Embed(title=f"🐠 {owner_name}'s aquarium", description="\n".join(lines), color=discord.Color.teal())


def market_embed(rows: list[Row]) -> discord.Embed:
    lines = []
    for row in rows:
        arrow = "▲" if row.change > 0 else "▼" if row.change < 0 else "•"
        note = f" ({row.season_note})" if row.season_note else ""
        lines.append(f"**{LOCATIONS[row.location][0]}** {row.price:,} {arrow} {abs(row.change):.0%}{note}")
    lines.append("\nSmall house prices against normal. Medium is 2.5x and Large 6x. "
                 "Prices move with the seasons, with how many houses sell in each area, and with how much "
                 "money /work and factories are paying out.")
    return discord.Embed(title="🏘️ Housing market", description="\n".join(lines), color=discord.Color.dark_gold())


class ConfirmView(discord.ui.View):
    """Yes/no on a big purchase. Only the person who asked can press it."""

    def __init__(self, owner_id: int, label: str, on_confirm: Callable[[], Awaitable[str]]):
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.on_confirm = on_confirm
        self.message: discord.Message | None = None
        self.confirm.label = label

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("That's not your house.", ephemeral=True)
        return False

    def _close(self) -> None:
        for child in self.children:
            child.disabled = True
        self.stop()

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._close()
        try:
            text = await self.on_confirm()
        except Refused as refused:
            text = str(refused)
        await interaction.response.edit_message(content=text, view=self)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._close()
        await interaction.response.edit_message(content="Never mind.", view=self)

    async def on_timeout(self) -> None:
        self._close()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
