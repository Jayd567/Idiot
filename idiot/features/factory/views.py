"""Embeds and buttons for /factory. The only other file in factory/ that
imports discord.py is commands.py."""
import time
from collections.abc import Awaitable, Callable

import discord

from . import market, monopoly, shifts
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
                 repair_cost: int | None = None) -> discord.Embed:
    """`subtitle` is e.g. "Medium", shown before the state on the first line."""
    headline, *rows = works_lines(works, progress, factor, repair_cost, now)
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
