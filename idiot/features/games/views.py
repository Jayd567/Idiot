"""discord.ui.View subclasses wiring the pure game logic (minesweeper.py,
sokoban.py, memory.py, simon.py, wordle.py) into actual clickable Discord
messages. This file (and commands.py) are the only places in games/ that
import discord.py. trivia.py doesn't need a class here at all -- its
question/answer flow resolves in a single response, handled directly in
commands.py, the same way gambling/commands.py handles coinflip/slots/
roulette without a dedicated View.
"""
import asyncio

import discord

from . import minesweeper, sokoban, memory, simon, wordle, payout
from .config import (
    SOKOBAN_LEVEL_REWARDS,
    MINESWEEPER_VIEW_TIMEOUT_SECONDS,
    SOKOBAN_VIEW_TIMEOUT_SECONDS,
    MEMORY_GRID_WIDTH,
    MEMORY_VIEW_TIMEOUT_SECONDS,
    SIMON_COLORS,
    SIMON_START_LENGTH,
    SIMON_MAX_LENGTH,
    SIMON_FLASH_SECONDS,
    SIMON_REWARD_PER_ROUND,
    SIMON_PERFECT_BONUS,
    WORDLE_MAX_GUESSES,
    WORDLE_REWARD_BY_GUESS_COUNT,
)


# --- Minesweeper -------------------------------------------------------

class _MinesweeperCellButton(discord.ui.Button):
    def __init__(self, x: int, y: int):
        super().__init__(style=discord.ButtonStyle.secondary, emoji="⬜", row=y)
        self.cell_x = x
        self.cell_y = y

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_cell_click(interaction, self.cell_x, self.cell_y)


class _MinesweeperFlagToggleButton(discord.ui.Button):
    def __init__(self, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="🚩 Flag mode: OFF", row=row)

    async def callback(self, interaction: discord.Interaction):
        await self.view.toggle_flag_mode(interaction)


class _MinesweeperGiveUpButton(discord.ui.Button):
    def __init__(self, row: int):
        super().__init__(style=discord.ButtonStyle.danger, label="Give up", row=row)

    async def callback(self, interaction: discord.Interaction):
        await self.view.give_up(interaction)


class MinesweeperView(discord.ui.View):
    def __init__(self, owner_id: int, board: minesweeper.Board, reward: int, difficulty_label: str,
                 redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=MINESWEEPER_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.board = board
        self.reward = reward
        self.difficulty_label = difficulty_label
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.flag_mode = False
        self.finished = False
        self.message: discord.Message | None = None

        controls_row = board.height  # first free row below the grid
        self._buttons: dict[tuple[int, int], _MinesweeperCellButton] = {}
        for y in range(board.height):
            for x in range(board.width):
                btn = _MinesweeperCellButton(x, y)
                self._buttons[(x, y)] = btn
                self.add_item(btn)
        self._flag_button = _MinesweeperFlagToggleButton(controls_row)
        self.add_item(self._flag_button)
        self.add_item(_MinesweeperGiveUpButton(controls_row))
        self._sync_buttons()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your game.", ephemeral=True)
            return False
        return True

    def _sync_buttons(self, reveal_all: bool = False) -> None:
        for (x, y), btn in self._buttons.items():
            kind, count = self.board.cell_kind(x, y, reveal_all=reveal_all)
            btn.label = None
            btn.disabled = False
            if kind == "closed":
                btn.emoji = "⬜"
                btn.style = discord.ButtonStyle.secondary
            elif kind == "flagged":
                btn.emoji = "🚩"
                btn.style = discord.ButtonStyle.secondary
            elif kind == "mine":
                btn.emoji = "💣"
                btn.style = discord.ButtonStyle.danger
                btn.disabled = True
            elif kind == "exploded":
                btn.emoji = "💥"
                btn.style = discord.ButtonStyle.danger
                btn.disabled = True
            elif kind == "number":
                btn.emoji = None
                # A zero-width space keeps the button non-empty (Discord
                # requires a label or emoji) while looking blank for a
                # revealed cell with no adjacent mines, matching real
                # Minesweeper's convention of showing nothing there.
                btn.label = str(count) if count else "​"
                btn.style = discord.ButtonStyle.success
                btn.disabled = True

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def _finish(self) -> None:
        self.finished = True
        if self.on_finish is not None:
            self.on_finish()

    async def toggle_flag_mode(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self.flag_mode = not self.flag_mode
        self._flag_button.label = f"🚩 Flag mode: {'ON' if self.flag_mode else 'OFF'}"
        await interaction.response.edit_message(view=self)

    async def handle_cell_click(self, interaction: discord.Interaction, x: int, y: int) -> None:
        if self.finished:
            await interaction.response.defer()
            return

        if self.flag_mode:
            self.board.toggle_flag(x, y)
            self._sync_buttons()
            await interaction.response.edit_message(view=self)
            return

        if self.board.state.get((x, y)) == minesweeper.FLAGGED:
            await interaction.response.defer()
            return

        hit_mine = self.board.reveal(x, y)
        if hit_mine:
            self._finish()
            self._sync_buttons(reveal_all=True)
            self._disable_all()
            embed = discord.Embed(
                title="💥 Boom.",
                description="You hit a mine. No reward this time.",
                color=discord.Color.red(),
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        if self.board.is_won():
            self._finish()
            self._sync_buttons(reveal_all=True)
            self._disable_all()
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, self.reward)
            embed = discord.Embed(
                title="🎉 Board cleared!",
                description=(
                    f"You earned **{awarded:,}** coins."
                    if awarded
                    else "Cleared, but the treasury/quota couldn't cover a payout right now."
                ),
                color=discord.Color.green(),
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        self._sync_buttons()
        await interaction.response.edit_message(view=self)

    async def give_up(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self._finish()
        self._sync_buttons(reveal_all=True)
        self._disable_all()
        embed = discord.Embed(title="🏳️ Gave up.", description="No reward this round.", color=discord.Color.dark_grey())
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Sokoban -------------------------------------------------------

class _SokobanDirectionButton(discord.ui.Button):
    def __init__(self, direction: str, emoji: str, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, emoji=emoji, row=row)
        self.direction = direction

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_move(interaction, self.direction)


class _SokobanRestartButton(discord.ui.Button):
    def __init__(self, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, emoji="🔁", label="Restart", row=row)

    async def callback(self, interaction: discord.Interaction):
        await self.view.restart(interaction)


class _SokobanGiveUpButton(discord.ui.Button):
    def __init__(self, row: int):
        super().__init__(style=discord.ButtonStyle.danger, label="Give up", row=row)

    async def callback(self, interaction: discord.Interaction):
        await self.view.give_up(interaction)


class SokobanView(discord.ui.View):
    def __init__(self, owner_id: int, level_index: int, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=SOKOBAN_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.level_index = level_index
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.game = sokoban.SokobanGame(level_index)
        self.finished = False
        self.message: discord.Message | None = None

        self.add_item(_SokobanDirectionButton("up", "⬆️", row=0))
        self.add_item(_SokobanDirectionButton("left", "⬅️", row=1))
        self.add_item(_SokobanDirectionButton("down", "⬇️", row=1))
        self.add_item(_SokobanDirectionButton("right", "➡️", row=1))
        self.add_item(_SokobanRestartButton(row=2))
        self.add_item(_SokobanGiveUpButton(row=2))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your game.", ephemeral=True)
            return False
        return True

    def _finish(self) -> None:
        self.finished = True
        if self.on_finish is not None:
            self.on_finish()

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def embed(self, note: str | None = None, color: discord.Color | None = None) -> discord.Embed:
        e = discord.Embed(
            title=f"📦 Sokoban — Level {self.level_index + 1}",
            description=self.game.render(),
            color=color or discord.Color.blurple(),
        )
        footer = f"Moves: {self.game.moves}"
        if note:
            footer += f" — {note}"
        e.set_footer(text=footer)
        return e

    async def handle_move(self, interaction: discord.Interaction, direction: str) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self.game.try_move(direction)
        if self.game.is_solved():
            self._finish()
            self._disable_all()
            base_reward = SOKOBAN_LEVEL_REWARDS[min(self.level_index, len(SOKOBAN_LEVEL_REWARDS) - 1)]
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, base_reward)
            e = self.embed("Solved!", color=discord.Color.green())
            e.add_field(
                name="Reward",
                value=f"**{awarded:,}** coins" if awarded else "Solved, but the treasury/quota couldn't cover a payout right now.",
            )
            await interaction.response.edit_message(embed=e, view=self)
            return
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def restart(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self.game = sokoban.SokobanGame(self.level_index)
        await interaction.response.edit_message(embed=self.embed("Restarted"), view=self)

    async def give_up(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self._finish()
        self._disable_all()
        await interaction.response.edit_message(embed=self.embed("Gave up", color=discord.Color.dark_grey()), view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Memory Match --------------------------------------------------------

class _MemoryCellButton(discord.ui.Button):
    def __init__(self, index: int, row: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="❓", row=row)
        self.cell_index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_cell_click(interaction, self.cell_index)


class _MemoryGiveUpButton(discord.ui.Button):
    def __init__(self, row: int):
        super().__init__(style=discord.ButtonStyle.danger, label="Give up", row=row)

    async def callback(self, interaction: discord.Interaction):
        await self.view.give_up(interaction)


class MemoryView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=MEMORY_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.game = memory.MemoryGame()
        self.finished = False
        self.message: discord.Message | None = None

        controls_row = MEMORY_GRID_WIDTH  # first free row below the 4-wide grid
        self._buttons: dict[int, _MemoryCellButton] = {}
        for index in range(len(self.game.symbols)):
            row = index // MEMORY_GRID_WIDTH
            btn = _MemoryCellButton(index, row=row)
            self._buttons[index] = btn
            self.add_item(btn)
        self.add_item(_MemoryGiveUpButton(controls_row))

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

    def _sync_buttons(self, reveal_all: bool = False) -> None:
        game = self.game
        for index, btn in self._buttons.items():
            if reveal_all or index in game.matched:
                btn.label = game.symbols[index]
                btn.style = discord.ButtonStyle.success if index in game.matched else discord.ButtonStyle.secondary
                btn.disabled = index in game.matched
            elif index == game.first_pick or (game.pending_mismatch and index in game.pending_mismatch):
                btn.label = game.symbols[index]
                btn.style = discord.ButtonStyle.primary if index == game.first_pick else discord.ButtonStyle.danger
                btn.disabled = False
            else:
                btn.label = "❓"
                btn.style = discord.ButtonStyle.secondary
                btn.disabled = False

    def embed(self, note: str | None = None, color: discord.Color | None = None) -> discord.Embed:
        e = discord.Embed(title="🧠 Memory Match", color=color or discord.Color.blurple())
        footer = f"Attempts: {self.game.attempts} — pairs found: {len(self.game.matched) // 2}/{len(self.game.symbols) // 2}"
        if note:
            footer += f" — {note}"
        e.set_footer(text=footer)
        return e

    async def handle_cell_click(self, interaction: discord.Interaction, index: int) -> None:
        if self.finished:
            await interaction.response.defer()
            return

        event = self.game.click(index)
        if event == "no_op":
            await interaction.response.defer()
            return

        if event == "matched_win":
            self._finish()
            self._sync_buttons(reveal_all=True)
            self._disable_all()
            reward_base = memory.compute_reward(self.game.attempts)
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, reward_base)
            embed = self.embed(
                note=f"Solved in {self.game.attempts} attempts!",
                color=discord.Color.green(),
            )
            embed.description = (
                f"You earned **{awarded:,}** coins." if awarded
                else "Solved, but the treasury/quota couldn't cover a payout right now."
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def give_up(self, interaction: discord.Interaction) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        self._finish()
        self._sync_buttons(reveal_all=True)
        self._disable_all()
        embed = self.embed(note="Gave up", color=discord.Color.dark_grey())
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Simon Says --------------------------------------------------------

# Not derived from SIMON_MAX_LENGTH -- flash/input for up to
# SIMON_MAX_LENGTH rounds comfortably fits inside ten minutes, and unlike
# the other games this one legitimately needs several message edits in a
# row (the flash animation) rather than one edit per click.
_SIMON_VIEW_TIMEOUT_SECONDS = 10 * 60


class _SimonColorButton(discord.ui.Button):
    def __init__(self, color: str):
        super().__init__(style=discord.ButtonStyle.secondary, label=color, row=0, disabled=True)
        self.color = color

    async def callback(self, interaction: discord.Interaction):
        await self.view.handle_click(interaction, self.color)


class SimonView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=_SIMON_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.game = simon.SimonGame()
        self.finished = False
        self.accepting_input = False
        self.message: discord.Message | None = None

        self._buttons: dict[str, _SimonColorButton] = {}
        for color in SIMON_COLORS:
            btn = _SimonColorButton(color)
            self._buttons[color] = btn
            self.add_item(btn)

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

    def status_embed(self, text: str, color: discord.Color | None = None) -> discord.Embed:
        e = discord.Embed(title="🎵 Simon Says", description=text, color=color or discord.Color.blurple())
        e.set_footer(text=f"Round {self.game.rounds_completed + 1} — sequence length {len(self.game.sequence)}")
        return e

    async def start(self) -> None:
        """Called by commands.py right after the initial message is sent
        (so self.message is already set) -- plays the flash phase for
        the current sequence, then opens input."""
        await self._flash_and_open_input()

    async def _flash_and_open_input(self) -> None:
        for color in self.game.sequence:
            await self.message.edit(embed=self.status_embed(f"Watch closely... {color}"))
            await asyncio.sleep(SIMON_FLASH_SECONDS)
        self.accepting_input = True
        for btn in self._buttons.values():
            btn.disabled = False
        await self.message.edit(embed=self.status_embed("Your turn! Repeat the sequence."), view=self)

    async def handle_click(self, interaction: discord.Interaction, color: str) -> None:
        if self.finished or not self.accepting_input:
            await interaction.response.defer()
            return

        event = self.game.click(color)

        if event == "wrong":
            self._finish()
            self._disable_all()
            reward_base = self.game.rounds_completed * SIMON_REWARD_PER_ROUND
            awarded = 0
            if reward_base > 0:
                awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, reward_base)
            desc = f"Wrong! You survived {self.game.rounds_completed} round(s)."
            desc += f" You earned **{awarded:,}** coins." if awarded else " No reward this time."
            await interaction.response.edit_message(embed=self.status_embed(desc, color=discord.Color.red()), view=self)
            return

        if event == "round_complete":
            if self.game.is_complete():
                self._finish()
                self._disable_all()
                reward_base = self.game.rounds_completed * SIMON_REWARD_PER_ROUND + SIMON_PERFECT_BONUS
                awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, reward_base)
                desc = f"🎉 Perfect! You cleared all {self.game.rounds_completed} rounds and earned **{awarded:,}** coins."
                await interaction.response.edit_message(embed=self.status_embed(desc, color=discord.Color.gold()), view=self)
                return

            self.accepting_input = False
            for btn in self._buttons.values():
                btn.disabled = True
            self.game.extend()
            await interaction.response.edit_message(
                embed=self.status_embed("Round clear! Watch the next sequence..."), view=self
            )
            await self._flash_and_open_input()
            return

        # event == "correct" -- mid-sequence, nothing to re-render yet.
        await interaction.response.defer()

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


# --- Wordle --------------------------------------------------------------

_WORDLE_FEEDBACK_EMOJI = {"green": "🟩", "yellow": "🟨", "black": "⬛"}


class _WordleGuessModal(discord.ui.Modal, title="Enter your guess"):
    guess_input = discord.ui.TextInput(label="5-letter word", min_length=5, max_length=5)

    def __init__(self, view: "WordleView"):
        super().__init__()
        self.view_ref = view

    async def on_submit(self, interaction: discord.Interaction):
        await self.view_ref.handle_guess(interaction, str(self.guess_input.value))


class _WordleGuessButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.primary, label="Guess")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_WordleGuessModal(self.view))


class WordleView(discord.ui.View):
    def __init__(self, owner_id: int, redis_client, guild_id: int, secret: str, coloredbg: bool, on_finish=None):
        super().__init__(timeout=_SIMON_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.secret = secret
        self.coloredbg = coloredbg
        self.on_finish = on_finish
        self.guesses: list[tuple[str, list[str]]] = []
        self.finished = False
        self.message: discord.Message | None = None
        self.yellow = "[48;2;181;159;59m"
        self.green = "[48;2;83;141;78m"
        self.black = "[48;2;18;18;19m"
        self.add_item(_WordleGuessButton())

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

    def embed(self, note: str | None = None, color: discord.Color | None = None) -> discord.Embed:
        e = discord.Embed(title="🟩 Wordle", color=color or discord.Color.blurple())
        if self.coloredbg == False:
            lines = [
                f"{''.join(_WORDLE_FEEDBACK_EMOJI[tag] for tag in feedback)}  `{guess}`"
                for guess, feedback in self.guesses
            ]
        elif self.guesses:
            lines = []
            for guess, feedback in self.guesses:
                listguess = list(guess)
                for i, color in enumerate(feedback):
                    listguess.insert(i*2, vars(self).get(color))
                lines.append(''.join(listguess))
            lines.insert(0, "```ansi")
            lines.append("[0m```")
        else:
            lines = []

        e.description = "\n".join(lines) if lines else "No guesses yet -- click Guess to start."
        footer = f"Guess {len(self.guesses)}/{WORDLE_MAX_GUESSES}"
        if note:
            footer += f" — {note}"
        e.set_footer(text=footer)
        return e

    async def handle_guess(self, interaction: discord.Interaction, raw_guess: str) -> None:
        if self.finished:
            await interaction.response.defer()
            return

        guess = raw_guess.strip().upper()
        if len(guess) != 5 or not guess.isalpha():
            await interaction.response.send_message("Your guess has to be a 5-letter word.", ephemeral=True)
            return

        feedback = wordle.evaluate(self.secret, guess)
        self.guesses.append((guess, feedback))

        if wordle.is_win(feedback):
            self._finish()
            self._disable_all()
            reward_base = WORDLE_REWARD_BY_GUESS_COUNT.get(
                len(self.guesses), WORDLE_REWARD_BY_GUESS_COUNT[WORDLE_MAX_GUESSES]
            )
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, reward_base)
            embed = self.embed(note=f"Solved in {len(self.guesses)}!", color=discord.Color.green())
            embed.description += f"\n\nYou earned **{awarded:,}** coins."
            await interaction.response.edit_message(embed=embed, view=self)
            return

        if len(self.guesses) >= WORDLE_MAX_GUESSES:
            self._finish()
            self._disable_all()
            embed = self.embed(note=f"Out of guesses! The word was {self.secret}.", color=discord.Color.red())
            await interaction.response.edit_message(embed=embed, view=self)
            return

        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
