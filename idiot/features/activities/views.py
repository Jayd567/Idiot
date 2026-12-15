"""discord.ui.View subclasses wiring the pure game logic (hunting.py,
digging.py, farming.py) into actual clickable Discord messages. This
file (and commands.py) are the only places in activities/ that import
discord.py.
"""
import discord

from . import hunting, digging, farming
from idiot.features.games import payout  # the shared "pay like /work" faucet path -- see games/payout.py
from idiot.features.economy.items import LEATHER, SCRAP_METAL, TIMBER
from idiot.features.factory import materials
from .config import (
    HUNT_SPOT_COUNT,
    HUNT_VIEW_TIMEOUT_SECONDS,
    DIG_GRID_WIDTH,
    DIG_VIEW_TIMEOUT_SECONDS,
    FARM_GRID_WIDTH,
    FARM_VIEW_TIMEOUT_SECONDS,
)


async def _material_note(redis_client, user_id: int, item_id: str) -> str:
    """A line for the result message if a factory material turned up too."""
    if await materials.maybe_drop(redis_client, user_id, item_id):
        return "\n" + materials.found_line(item_id)
    return ""


# --- Hunting -------------------------------------------------------------

class _HuntSpotButton(discord.ui.Button):
    def __init__(self, index: int):
        # Discord fits at most 5 buttons in a row, so the spots go in rows of 3.
        super().__init__(style=discord.ButtonStyle.secondary, label="🌳", row=index // 3)
        self.spot_index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_pick(interaction, self.spot_index)


class HuntView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=HUNT_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.game = hunting.HuntGame()
        self.finished = False
        self.message: discord.Message | None = None
        self._buttons = [_HuntSpotButton(i) for i in range(HUNT_SPOT_COUNT)]
        for btn in self._buttons:
            self.add_item(btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your hunt.", ephemeral=True)
            return False
        return True

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def _finish(self) -> None:
        self.finished = True
        if self.on_finish is not None:
            self.on_finish()

    def embed(self) -> discord.Embed:
        return discord.Embed(
            title="🔫 Hunting",
            description="Pick a spot in the brush to check for game.",
            color=discord.Color.dark_green(),
        )

    async def handle_pick(self, interaction: discord.Interaction, index: int) -> None:
        if self.finished:
            await interaction.response.defer()
            return

        catch = self.game.pick(index)
        self._finish()
        for i, btn in enumerate(self._buttons):
            found = self.game.spot_catches[i]
            btn.label = found.emoji
            btn.disabled = True
            if i == index:
                btn.style = discord.ButtonStyle.success if found.max_reward > 0 else discord.ButtonStyle.secondary

        reward_base = catch.roll_reward()
        awarded = 0
        if reward_base > 0:
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, reward_base)

        if reward_base <= 0:
            desc = f"{catch.emoji} **{catch.label}**. Nothing to bring home this time."
            color = discord.Color.dark_grey()
        elif awarded:
            desc = f"{catch.emoji} **{catch.label}**! You earned **{awarded:,}** coins."
            color = discord.Color.green()
        else:
            desc = f"{catch.emoji} **{catch.label}**! But the treasury/quota couldn't cover a payout right now."
            color = discord.Color.gold()
        desc += await _material_note(self.redis_client, self.owner_id, LEATHER)

        embed = self.embed()
        embed.description = desc
        embed.color = color
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Digging ---------------------------------------------------------------

class _DigSpotButton(discord.ui.Button):
    def __init__(self, index: int, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="⬜", row=row)
        self.spot_index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_pick(interaction, self.spot_index)


class DigView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=DIG_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.game = digging.DigGame()
        self.finished = False
        self.message: discord.Message | None = None
        self._buttons = [
            _DigSpotButton(i, row=i // DIG_GRID_WIDTH) for i in range(len(self.game.spot_finds))
        ]
        for btn in self._buttons:
            self.add_item(btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your dig.", ephemeral=True)
            return False
        return True

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def _finish(self) -> None:
        self.finished = True
        if self.on_finish is not None:
            self.on_finish()

    def embed(self) -> discord.Embed:
        return discord.Embed(
            title="🪏 Digging",
            description="Pick a spot to dig.",
            color=discord.Color.dark_gold(),
        )

    async def handle_pick(self, interaction: discord.Interaction, index: int) -> None:
        if self.finished:
            await interaction.response.defer()
            return

        find = self.game.pick(index)
        self._finish()
        for i, btn in enumerate(self._buttons):
            found = self.game.spot_finds[i]
            btn.label = found.emoji
            btn.disabled = True
            if i == index:
                btn.style = discord.ButtonStyle.success if found.max_reward > 0 else discord.ButtonStyle.secondary

        reward_base = find.roll_reward()
        awarded = 0
        if reward_base > 0:
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, reward_base)

        if reward_base <= 0:
            desc = f"{find.emoji} **{find.label}**. Nothing worth keeping."
            color = discord.Color.dark_grey()
        elif awarded:
            desc = f"{find.emoji} **{find.label}**! You earned **{awarded:,}** coins."
            color = discord.Color.green()
        else:
            desc = f"{find.emoji} **{find.label}**! But the treasury/quota couldn't cover a payout right now."
            color = discord.Color.gold()
        desc += await _material_note(self.redis_client, self.owner_id, SCRAP_METAL)

        embed = self.embed()
        embed.description = desc
        embed.color = color
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Farming -----------------------------------------------------------

class _FarmPlotButton(discord.ui.Button):
    def __init__(self, index: int, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="🟫", row=row)
        self.plot_index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_harvest(interaction, self.plot_index)


class _FarmCashOutButton(discord.ui.Button):
    def __init__(self, row: int):
        super().__init__(style=discord.ButtonStyle.success, label="Cash out", row=row)

    async def callback(self, interaction: discord.Interaction):
        await self.view.cash_out(interaction)


class FarmView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=FARM_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.game = farming.FarmGame()
        self.finished = False
        self.total_reward = 0
        self.message: discord.Message | None = None

        cash_out_row = FARM_GRID_WIDTH  # first free row below the plot grid
        self._buttons = [
            _FarmPlotButton(i, row=i // FARM_GRID_WIDTH) for i in range(len(self.game.plot_crops))
        ]
        for btn in self._buttons:
            self.add_item(btn)
        self.add_item(_FarmCashOutButton(cash_out_row))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your field.", ephemeral=True)
            return False
        return True

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def _finish(self) -> None:
        self.finished = True
        if self.on_finish is not None:
            self.on_finish()

    def embed(self, note: str | None = None, color: discord.Color | None = None) -> discord.Embed:
        e = discord.Embed(title="🌾 Farming", color=color or discord.Color.dark_green())
        harvested = len(self.game.harvested)
        footer = f"Harvested {harvested}/{len(self.game.plot_crops)} plots — running total {self.total_reward:,} coins"
        e.description = note or "Harvest each plot, or cash out any time to bank what you've already got."
        e.set_footer(text=footer)
        return e

    async def _settle(self, interaction: discord.Interaction, note: str) -> None:
        self._finish()
        self._disable_all()
        awarded = 0
        if self.total_reward > 0:
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, self.total_reward)
        desc = f"{note} You earned **{awarded:,}** coins." if awarded else f"{note} No payout available right now."
        desc += await _material_note(self.redis_client, self.owner_id, TIMBER)
        embed = self.embed(note=desc, color=discord.Color.green() if awarded else discord.Color.dark_grey())
        await interaction.response.edit_message(embed=embed, view=self)

    async def handle_harvest(self, interaction: discord.Interaction, index: int) -> None:
        if self.finished:
            await interaction.response.defer()
            return

        crop = self.game.harvest(index)
        btn = self._buttons[index]
        btn.label = crop.emoji
        btn.disabled = True
        btn.style = discord.ButtonStyle.success if crop.max_reward > 0 else discord.ButtonStyle.secondary
        self.total_reward += crop.roll_reward()

        if self.game.is_fully_harvested():
            await self._settle(interaction, "Field fully harvested!")
            return

        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def cash_out(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        await self._settle(interaction, "Cashed out.")

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
