"""Embeds and buttons for /factory. The only other file in factory/ that
imports discord.py is commands.py."""
import time
from collections.abc import Awaitable, Callable

import discord

from . import market, monopoly, shifts
from .modifiers import Modifier, describe
from .store import Progress, Refused, Works

BAR_CELLS = 10
TIREDNESS_TEXT = {0: "rested", 1: "tired", 2: "exhausted"}


def stars(tier: int) -> str:
    return "★" * tier


def crates_text(crates: dict[int, int]) -> str:
    return ", ".join(f"{count:,} {stars(tier)}" for tier, count in sorted(crates.items(), reverse=True)) or "none"


def duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


def bar(done: float) -> str:
    filled = round(max(0.0, min(1.0, done)) * BAR_CELLS)
    return "█" * filled + "░" * (BAR_CELLS - filled)


def works_lines(works: Works, progress: Progress, factor: float, repair_cost: int | None, now: float) -> list[str]:
    """The body shared by factory and monopoly status."""
    shift = works.shift
    lines = []
    if shift is None:
        lines.append("Idle. Start a shift with `/factory start`.")
        lines.append(f"Crew       {TIREDNESS_TEXT[shifts.rested(works.tiredness, now - works.last_shift_end)]}")
    else:
        state = {"running": "Running", "broken": "Broken down", "done": "Shift over"}[progress.state]
        left = f"  ·  {duration(progress.seconds_left)} left" if progress.state != "done" else ""
        lines.append(f"{state}{left}")
        lines.append(f"Shift      {bar(1 - progress.seconds_left / shift.length)}  {shift.hours}h")
        lines.append(f"Crew       {shift.workers} workers · {TIREDNESS_TEXT[works.tiredness]}")
        lines.append(f"Made       {progress.made:,} crates {stars(shift.tier)}  ({progress.ready:,} ready to collect)")
        if progress.state == "broken":
            lines.append(f"Status     🔧 Broken. Fix it with /factory repair ({repair_cost:,} coins or 1 Scrap Metal)")
        elif progress.state == "running":
            lines.append("Status     ✅ Working")
    if works.stored:
        lines.append(f"Waiting    {crates_text(works.stored)} crates")
    lines.append(f"Market     {market.trend_text(factor)}")
    return lines


def status_embed(title: str, subtitle: str, works: Works, progress: Progress, factor: float, now: float,
                 repair_cost: int | None = None, modifiers: list[str] | None = None) -> discord.Embed:
    """`subtitle` is e.g. "Medium", shown before the state on the first line.
    `modifiers` are equipped names, with None for an empty slot."""
    headline, *rows = works_lines(works, progress, factor, repair_cost, now)
    if modifiers is not None:
        rows.append(f"Modifiers  {', '.join(name or '—' for name in modifiers)}")
    embed = discord.Embed(title=title, color=discord.Color.dark_teal())
    embed.description = f"{subtitle}  ·  {headline}\n```\n" + "\n".join(rows) + "\n```"
    return embed


class CollectView(discord.ui.View):
    """Shown after /factory collect. The crates are already in the owner's
    inventory, so letting this time out loses nothing."""

    def __init__(self, owner_id: int, sell: Callable[[float], Awaitable[int]]):
        """`sell(now)` sells the collected crates and returns the coins paid."""
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.sell = sell
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("These aren't your crates.", ephemeral=True)
        return False

    def _close(self) -> None:
        for child in self.children:
            child.disabled = True
        self.stop()

    @discord.ui.button(label="Sell all now", style=discord.ButtonStyle.success)
    async def sell_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        coins = await self.sell(time.time())
        self._close()
        if coins:
            text = f"Sold for **{coins:,}** coins."
        else:
            text = "The treasury or this server's daily quota can't pay right now, so the crates stay in your inventory."
        await interaction.response.edit_message(content=text, view=self)

    @discord.ui.button(label="Keep in inventory", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._close()
        await interaction.response.edit_message(
            content="Kept in your inventory. Sell them later with `/factory sell`.", view=self
        )

    async def on_timeout(self) -> None:
        self._close()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class InviteView(discord.ui.View):
    """Accept/Decline for a /monopoly invite. Only the invited player can answer."""

    def __init__(self, redis_client, inviter: discord.Member, invitee: discord.Member, name: str, guild_id: int):
        super().__init__(timeout=300)
        self.redis_client = redis_client
        self.inviter = inviter
        self.invitee = invitee
        self.name = name
        self.guild_id = guild_id
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.invitee.id:
            return True
        await interaction.response.send_message("This invite isn't for you.", ephemeral=True)
        return False

    def _close(self) -> None:
        for child in self.children:
            child.disabled = True
        self.stop()

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._close()
        try:
            await monopoly.merge(self.redis_client, self.inviter, self.invitee, self.name, self.guild_id, time.time())
        except Refused as refused:
            await interaction.response.edit_message(content=f"Couldn't merge: {refused}", view=self)
            return
        await interaction.response.edit_message(
            content=f"🏢 **{self.name}** is open for business. Either of you can run it with the `/factory` commands.",
            view=self,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.secondary)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._close()
        await interaction.response.edit_message(content="Invite declined.", view=self)

    async def on_timeout(self) -> None:
        self._close()
        if self.message is not None:
            try:
                await self.message.edit(content="This invite expired.", view=self)
            except discord.HTTPException:
                pass


# --- Modifiers ----------------------------------------------------------------

MODS_PER_PAGE = 15


def mod_line(mod: Modifier, capped: bool = False) -> str:
    note = " (capped)" if capped else ""
    return f"**{mod.name}** · {mod.rarity.title()} · {describe(mod)}{note}"


def mods_embed(title: str, equipped: list[Modifier | None], capped: set[str], collected: list[Modifier],
               total: int, page: int) -> discord.Embed:
    pages = max(1, -(-len(collected) // MODS_PER_PAGE))
    page = min(max(1, page), pages)
    lines = ["**Equipped**"]
    for slot, mod in enumerate(equipped, start=1):
        lines.append(f"{slot}. {mod_line(mod, mod.lever in capped)}" if mod else f"{slot}. —")
    lines.append(f"\n**Collection** ({len(collected)} / {total})")
    shown = collected[(page - 1) * MODS_PER_PAGE: page * MODS_PER_PAGE]
    lines += [mod_line(mod) for mod in shown] or ["Nothing yet. Production milestones unlock new ones."]
    embed = discord.Embed(title=title, description="\n".join(lines), color=discord.Color.dark_teal())
    embed.set_footer(text=f"Page {page} of {pages} · Change them between shifts with /factory equip")
    return embed


class OfferView(discord.ui.View):
    """Pick one of three modifiers after a milestone. Ignoring it is fine:
    the offer waits for next time."""

    def __init__(self, owner_id: int, offer: list[Modifier], pick: Callable[[str], Awaitable[Modifier]]):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.pick = pick
        self.message: discord.Message | None = None
        for mod in offer:
            button = discord.ui.Button(label=f"{mod.name} · {mod.rarity.title()}", style=discord.ButtonStyle.primary,
                                       custom_id=f"factory-offer:{mod.id}")
            button.callback = self._picker(mod.id)
            self.add_item(button)

    def _picker(self, mod_id: str):
        async def callback(interaction: discord.Interaction):
            try:
                mod = await self.pick(mod_id)
            except Refused as refused:
                await interaction.response.send_message(str(refused), ephemeral=True)
                return
            self._close()
            await interaction.response.edit_message(
                content=f"Added **{mod.name}** to your collection. Equip it with /factory equip.", view=self
            )
        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("That's not your milestone.", ephemeral=True)
        return False

    def _close(self) -> None:
        for child in self.children:
            child.disabled = True
        self.stop()

    async def on_timeout(self) -> None:
        self._close()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


def offer_text(lifetime: int, offer: list[Modifier]) -> str:
    lines = [f"📈 Milestone: {lifetime:,} crates. Pick one:"]
    lines += [f"• {mod_line(mod)}" for mod in offer]
    return "\n".join(lines)
