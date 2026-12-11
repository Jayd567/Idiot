"""The Blackjack, Scratch, and horse racing lobby discord.ui.Views --
these are the ones that need more than one step (coinflip/slots/roulette
resolve instantly in commands.py and never need a View at all).
Hit/Stand/Double Down are wired with direct `.callback` assignment rather
than Button subclasses, a different valid pattern from games/views.py's
subclassing -- both exist in this codebase; ScratchView below uses the
Button subclass style instead, since each of its 9 buttons needs its own
cell index the way games/views.py's Minesweeper cells do.
"""
import asyncio

import discord

from . import blackjack as bj
from . import horserace
from . import scratch
from . import wagering
from .config import (
    BLACKJACK_BLACKJACK_PAYOUT_MULTIPLIER,
    BLACKJACK_VIEW_TIMEOUT_SECONDS,
    SCRATCH_HIDDEN_EMOJI,
    SCRATCH_PICKS_REQUIRED,
    SCRATCH_VIEW_TIMEOUT_SECONDS,
    HORSE_RACE_MIN_HORSES,
    HORSE_RACE_MAX_HORSES,
    HORSE_RACE_LOBBY_SECONDS,
    HORSE_RACE_TRACK_LENGTH,
    HORSE_RACE_TICK_SECONDS,
    HORSE_RACE_RAKE_FRACTION,
)


def _render_hand(cards: list, hide_second: bool = False) -> str:
    if hide_second and len(cards) >= 2:
        shown = [bj.card_label(cards[0]), "🂠"]
        return " ".join(shown)
    return " ".join(bj.card_label(c) for c in cards)


class BlackjackView(discord.ui.View):
    def __init__(self, owner_id: int, guild_id: int, bet: int, redis_client, on_finish=None):
        super().__init__(timeout=BLACKJACK_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.bet = bet
        self.redis_client = redis_client
        self.on_finish = on_finish
        self.hand = bj.BlackjackHand()
        self.hand.deal_initial()
        self.finished = False
        self.message: discord.Message | None = None

        self.hit_button = discord.ui.Button(style=discord.ButtonStyle.primary, label="Hit")
        self.hit_button.callback = self._on_hit
        self.stand_button = discord.ui.Button(style=discord.ButtonStyle.secondary, label="Stand")
        self.stand_button.callback = self._on_stand
        self.double_button = discord.ui.Button(style=discord.ButtonStyle.success, label="Double Down")
        self.double_button.callback = self._on_double
        self.add_item(self.hit_button)
        self.add_item(self.stand_button)
        self.add_item(self.double_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your game.", ephemeral=True)
            return False
        return True

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def _finish(self) -> None:
        self.finished = True
        if self.on_finish is not None:
            self.on_finish()

    def _current_total_bet(self) -> int:
        return self.bet * 2 if self.hand.doubled else self.bet

    def embed(self, reveal_dealer: bool, note: str | None = None, color: discord.Color | None = None) -> discord.Embed:
        e = discord.Embed(title="🃏 Blackjack", color=color or discord.Color.blurple())
        e.add_field(
            name=f"Your hand ({self.hand.player_total()})",
            value=_render_hand(self.hand.player),
            inline=False,
        )
        dealer_label = f"Dealer's hand ({self.hand.dealer_total()})" if reveal_dealer else "Dealer's hand"
        e.add_field(
            name=dealer_label,
            value=_render_hand(self.hand.dealer, hide_second=not reveal_dealer),
            inline=False,
        )
        footer = f"Bet: {self._current_total_bet():,} coins"
        if note:
            footer += f" — {note}"
        e.set_footer(text=footer)
        return e

    async def _settle(self, interaction: discord.Interaction) -> None:
        """Centralized resolution -- called from resolve_at_deal() (a
        natural on the deal), both button handlers that can end the hand
        (stand, double), and on_timeout(). Figures out the gross return
        multiplier for the outcome, pays it out through wagering.py
        (which already accounts for the fact the bet itself was taken up
        front), and edits the message to show the result."""
        self._finish()
        self._disable_all()
        total_bet = self._current_total_bet()
        outcome = self.hand.outcome()

        if outcome == "player_blackjack":
            gross = int(round(total_bet * (1 + BLACKJACK_BLACKJACK_PAYOUT_MULTIPLIER)))
            title, color = "🂡 Blackjack!", discord.Color.gold()
        elif outcome in ("push_blackjack", "push"):
            gross = total_bet
            title, color = "🤝 Push.", discord.Color.light_grey()
        elif outcome in ("dealer_bust", "player_win"):
            gross = total_bet * 2
            title, color = "🎉 You win!", discord.Color.green()
        else:  # "player_bust" or "dealer_win"
            gross = 0
            title, color = "💥 You lose." if outcome == "player_bust" else "😔 Dealer wins.", discord.Color.red()

        net = await wagering.pay_winnings(self.redis_client, self.owner_id, self.guild_id, gross) if gross else 0
        e = self.embed(reveal_dealer=True, color=color)
        e.title = title
        if gross == 0:
            e.add_field(name="Result", value="No payout.", inline=False)
        elif gross == total_bet:
            e.add_field(name="Result", value=f"Bet returned: **{net:,}** coins", inline=False)
        else:
            e.add_field(name="Result", value=f"Paid out **{net:,}** coins", inline=False)

        if interaction.response.is_done():
            if self.message is not None:
                try:
                    await self.message.edit(embed=e, view=self)
                except Exception:
                    pass
        else:
            await interaction.response.edit_message(embed=e, view=self)

    async def resolve_at_deal(self, interaction: discord.Interaction) -> bool:
        """Call right after dealing -- handles the case where the very
        first two cards are already a natural (player and/or dealer
        blackjack), which ends the hand before any button is even
        clickable. Returns True if the hand ended here."""
        if self.hand.player_blackjack() or self.hand.dealer_blackjack():
            await self._settle(interaction)
            return True
        return False

    async def _on_hit(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self.hand.player_hit()
        self.double_button.disabled = True  # double down only ever allowed on the first decision
        if self.hand.player_busted():
            await self._settle(interaction)
            return
        await interaction.response.edit_message(embed=self.embed(reveal_dealer=False), view=self)

    async def _on_stand(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self.hand.play_dealer()
        await self._settle(interaction)

    async def _on_double(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        # Doubling risks a second bet of the same size -- charge it up
        # front just like the original bet, and simply decline (leaving
        # the hand untouched) if they can't cover it.
        covered = await wagering.place_bet(self.redis_client, self.owner_id, self.guild_id, self.bet)
        if not covered:
            await interaction.response.send_message("You don't have enough coins left to double down.", ephemeral=True)
            return
        self.hand.double_down()
        if self.hand.player_busted():
            await self._settle(interaction)
            return
        self.hand.play_dealer()
        await self._settle(interaction)

    async def on_timeout(self) -> None:
        if self.finished:
            return
        # Treated the same as standing where the hand is left -- the
        # player already has cards in play and coins already wagered, so
        # walking away shouldn't just vanish the bet with no resolution.
        self.hand.play_dealer()
        self._finish()
        self._disable_all()
        total_bet = self._current_total_bet()
        outcome = self.hand.outcome()
        if outcome == "player_blackjack":
            gross = int(round(total_bet * (1 + BLACKJACK_BLACKJACK_PAYOUT_MULTIPLIER)))
        elif outcome in ("push_blackjack", "push"):
            gross = total_bet
        elif outcome in ("dealer_bust", "player_win"):
            gross = total_bet * 2
        else:
            gross = 0
        if gross:
            await wagering.pay_winnings(self.redis_client, self.owner_id, self.guild_id, gross)
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Scratch card --------------------------------------------------------

class _ScratchCellButton(discord.ui.Button):
    def __init__(self, index: int, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, label=SCRATCH_HIDDEN_EMOJI, row=row)
        self.cell_index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_cell_click(interaction, self.cell_index)


class ScratchView(discord.ui.View):
    def __init__(self, owner_id: int, guild_id: int, bet: int, grid: list, redis_client, on_finish=None):
        super().__init__(timeout=SCRATCH_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.bet = bet
        self.grid = grid  # the 9 symbols, already decided -- see scratch.generate_grid()
        self.redis_client = redis_client
        self.on_finish = on_finish
        self.revealed: dict[int, str] = {}
        self.finished = False
        self.message: discord.Message | None = None

        self._buttons: dict[int, _ScratchCellButton] = {}
        for index in range(len(grid)):
            row, col = divmod(index, 3)
            btn = _ScratchCellButton(index, row=row)
            self._buttons[index] = btn
            self.add_item(btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your scratch card.", ephemeral=True)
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
        e = discord.Embed(title="🎫 Scratch card", color=color or discord.Color.blurple())
        remaining = SCRATCH_PICKS_REQUIRED - len(self.revealed)
        footer = f"Bet: {self.bet:,} coins"
        if not self.finished and remaining > 0:
            footer += f" — pick {remaining} more cell{'s' if remaining != 1 else ''}"
        if note:
            footer += f" — {note}"
        e.set_footer(text=footer)
        return e

    async def handle_cell_click(self, interaction: discord.Interaction, index: int) -> None:
        if self.finished or index in self.revealed:
            await interaction.response.defer()
            return

        symbol = self.grid[index]
        self.revealed[index] = symbol
        btn = self._buttons[index]
        btn.label = symbol
        btn.disabled = True
        btn.style = discord.ButtonStyle.primary

        if len(self.revealed) < SCRATCH_PICKS_REQUIRED:
            await interaction.response.edit_message(embed=self.embed(), view=self)
            return

        # That was the third pick -- reveal the rest of the card for
        # show (it was always decided, scratching just uncovers it), then
        # settle based only on the 3 cells actually picked.
        self._finish()
        for other_index, other_btn in self._buttons.items():
            if other_index not in self.revealed:
                other_btn.label = self.grid[other_index]
        self._disable_all()

        picked_symbols = [self.revealed[i] for i in sorted(self.revealed)]
        multiplier = scratch.evaluate(picked_symbols)
        if multiplier > 0:
            gross = int(round(self.bet * multiplier))
            net = await wagering.pay_winnings(self.redis_client, self.owner_id, self.guild_id, gross)
            e = self.embed(note=f"Matched {picked_symbols[0]}{picked_symbols[0]}{picked_symbols[0]}!", color=discord.Color.gold())
            e.add_field(name="🎉 Jackpot!" if multiplier >= 100 else "You won!", value=f"**{net:,}** coins", inline=False)
        else:
            e = self.embed(note="No match.", color=discord.Color.red())
            e.add_field(name="No win", value=f"Lost your **{self.bet:,}**-coin ticket.", inline=False)
        await interaction.response.edit_message(embed=e, view=self)

    async def on_timeout(self) -> None:
        if self.finished:
            return
        # Abandoned partway through -- the ticket price was already spent
        # up front (see commands.py), so an incomplete card just resolves
        # as a loss rather than leaving anything dangling.
        self._finish()
        for index, btn in self._buttons.items():
            if index not in self.revealed:
                btn.label = self.grid[index]
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Horse racing (multiplayer) ------------------------------------------

class HorseRaceLobbyView(discord.ui.View):
    """One horse per bettor, everyone staking the same fixed bet the host
    set when opening the lobby. Uses the View's own `timeout` (fired via
    on_timeout()) as the lobby's fixed countdown -- same idiom every
    other View in this codebase already uses for "this expired, wrap it
    up" (Minesweeper/Sokoban/Blackjack/Scratch), just repurposed here to
    close a lobby instead of ending an already-started game.
    """

    def __init__(self, host_id: int, bet: int, guild_id: int, redis_client, on_finish=None):
        super().__init__(timeout=HORSE_RACE_LOBBY_SECONDS)
        self.host_id = host_id
        self.bet = bet
        self.guild_id = guild_id
        self.redis_client = redis_client
        self.on_finish = on_finish
        self.entrants: dict[int, horserace.Entrant] = {}
        self.started = False
        self.cancelled = False
        self.message: discord.Message | None = None
        self._race_task = None  # holds a strong reference so asyncio doesn't GC it mid-race

        self.join_button = discord.ui.Button(style=discord.ButtonStyle.success, label=f"🐎 Join ({bet:,} coins)")
        self.join_button.callback = self._on_join
        self.start_button = discord.ui.Button(style=discord.ButtonStyle.primary, label="▶️ Start now")
        self.start_button.callback = self._on_start_now
        self.add_item(self.join_button)
        self.add_item(self.start_button)

    def add_entrant(self, user_id: int, display_name: str) -> horserace.Entrant:
        used_names = {e.horse_name for e in self.entrants.values()}
        horse_name = horserace.pick_horse_name(used_names)
        entrant = horserace.Entrant(user_id=user_id, display_name=display_name, horse_name=horse_name)
        self.entrants[user_id] = entrant
        return entrant

    def _finish(self) -> None:
        if self.on_finish is not None:
            self.on_finish()

    def lobby_embed(self, note: str | None = None) -> discord.Embed:
        lines = [f"🐎 **{e.horse_name}** — {e.display_name}" for e in self.entrants.values()]
        pot = self.bet * len(self.entrants)
        description = "\n".join(lines) if lines else "_Nobody's joined yet._"
        e = discord.Embed(title="🏇 Horse race forming!", description=description, color=discord.Color.blurple())
        e.add_field(name="Bet per rider", value=f"{self.bet:,} coins", inline=True)
        e.add_field(name="Pot so far", value=f"{pot:,} coins", inline=True)
        e.add_field(name="Riders", value=f"{len(self.entrants)}/{HORSE_RACE_MAX_HORSES} (need {HORSE_RACE_MIN_HORSES}+)", inline=True)
        e.set_footer(text=note or f"Lobby closes in ~{HORSE_RACE_LOBBY_SECONDS}s, or once it fills up.")
        return e

    async def _on_join(self, interaction: discord.Interaction) -> None:
        if self.started or self.cancelled:
            await interaction.response.defer()
            return
        if interaction.user.id in self.entrants:
            await interaction.response.send_message("You're already in this race.", ephemeral=True)
            return
        if len(self.entrants) >= HORSE_RACE_MAX_HORSES:
            await interaction.response.send_message("This race is already full.", ephemeral=True)
            return

        placed = await wagering.place_bet(self.redis_client, interaction.user.id, self.guild_id, self.bet)
        if not placed:
            await interaction.response.send_message(f"You don't have {self.bet:,} coins to join.", ephemeral=True)
            return

        self.add_entrant(interaction.user.id, interaction.user.display_name)

        if len(self.entrants) >= HORSE_RACE_MAX_HORSES:
            self.started = True
            self.stop()
            await interaction.response.edit_message(embed=self.lobby_embed(note="Field is full — race starting now!"), view=None)
            self._race_task = asyncio.create_task(self.run_race())
            return

        await interaction.response.edit_message(embed=self.lobby_embed(), view=self)

    async def _on_start_now(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("Only the host can start the race early.", ephemeral=True)
            return
        if self.started or self.cancelled:
            await interaction.response.defer()
            return
        if len(self.entrants) < HORSE_RACE_MIN_HORSES:
            await interaction.response.send_message(f"Need at least {HORSE_RACE_MIN_HORSES} riders first.", ephemeral=True)
            return

        self.started = True
        self.stop()
        await interaction.response.edit_message(embed=self.lobby_embed(note="Race starting now!"), view=None)
        self._race_task = asyncio.create_task(self.run_race())

    async def on_timeout(self) -> None:
        if self.started or self.cancelled:
            return
        if len(self.entrants) < HORSE_RACE_MIN_HORSES:
            self.cancelled = True
            for entrant in self.entrants.values():
                await wagering.refund_bet(self.redis_client, entrant.user_id, self.guild_id, self.bet)
            self._finish()
            if self.message is not None:
                try:
                    await self.message.edit(
                        embed=self.lobby_embed(note="Not enough riders joined in time — everyone's been refunded."),
                        view=None,
                    )
                except Exception:
                    pass
            return
        self.started = True
        await self.run_race()

    async def run_race(self) -> None:
        """Animates the race by repeatedly editing self.message -- called
        either from a button handler (wrapped in asyncio.create_task so
        the triggering interaction can return immediately) or directly
        from on_timeout (which discord.py already runs as its own task)."""
        entrants = list(self.entrants.values())
        track_length = HORSE_RACE_TRACK_LENGTH

        def _render() -> discord.Embed:
            lines = [
                f"**{e.horse_name}** ({e.display_name})\n{horserace.render_track(e.position, track_length)}"
                for e in entrants
            ]
            embed = discord.Embed(title="🏇 They're off!", description="\n\n".join(lines), color=discord.Color.gold())
            embed.set_footer(text=f"Pot: {self.bet * len(entrants):,} coins")
            return embed

        if self.message is not None:
            try:
                await self.message.edit(embed=_render(), view=None)
            except Exception:
                pass

        winner = None
        while winner is None:
            await asyncio.sleep(HORSE_RACE_TICK_SECONDS)
            horserace.advance(entrants)
            winner = horserace.find_winner(entrants, track_length)
            if self.message is not None:
                try:
                    await self.message.edit(embed=_render())
                except Exception:
                    pass

        pot = self.bet * len(entrants)
        net_pot = int(pot * (1 - HORSE_RACE_RAKE_FRACTION))
        payout = await wagering.pay_winnings(self.redis_client, winner.user_id, self.guild_id, net_pot)

        lines = [
            f"**{e.horse_name}** ({e.display_name})\n{horserace.render_track(e.position, track_length)}"
            for e in entrants
        ]
        result_embed = discord.Embed(
            title=f"🏆 {winner.horse_name} wins!",
            description="\n\n".join(lines),
            color=discord.Color.gold(),
        )
        result_embed.add_field(
            name="Payout",
            value=f"{winner.display_name} takes **{payout:,}** coins (pot of {pot:,}, minus a {int(HORSE_RACE_RAKE_FRACTION * 100)}% house rake).",
            inline=False,
        )
        if self.message is not None:
            try:
                await self.message.edit(embed=result_embed)
            except Exception:
                pass
        self._finish()
