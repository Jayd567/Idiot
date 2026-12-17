"""Slash commands for the button/embed mini-games. Same shape as
economy/commands.py: this is the only file in games/ that knows what a
Discord interaction is; minesweeper.py/sokoban.py are pure logic and
views.py wires them into Views, so this file is mostly parameter
handling + cooldown checks + kicking off a View.
"""
import logging

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic  # reuses economy's Redis client + lock model, not a second connection
from . import minesweeper, trivia, wordle, payout
from .sokoban import LEVELS
from .views import MinesweeperView, SokobanView, MemoryView, SimonView, WordleView
from .config import (
    MINESWEEPER_COOLDOWN_SECONDS,
    MINESWEEPER_GRID_WIDTH,
    MINESWEEPER_GRID_HEIGHT,
    MINESWEEPER_DIFFICULTIES,
    SOKOBAN_COOLDOWN_SECONDS,
    MEMORY_COOLDOWN_SECONDS,
    TRIVIA_COOLDOWN_SECONDS,
    TRIVIA_VIEW_TIMEOUT_SECONDS,
    SIMON_COOLDOWN_SECONDS,
    WORDLE_COOLDOWN_SECONDS,
)

log = logging.getLogger("claude-bot")

# Prevents one person from opening a second board/puzzle while their
# first is still active -- purely an in-memory guard (not Redis), so it
# resets on a bot restart. That's fine: worst case after a restart is
# someone can start a second game they "shouldn't" have been able to,
# which costs nothing but a little fairness, not any actual coins.
_active_users: set[int] = set()


def _cooldown_key(prefix: str, user_id: int) -> str:
    return f"games:cooldown:{prefix}:{user_id}"


async def _check_cooldown(redis_client, prefix: str, user_id: int, seconds: int) -> int | None:
    key = _cooldown_key(prefix, user_id)
    ttl = await redis_client.ttl(key)
    if ttl and ttl > 0:
        return ttl
    await redis_client.set(key, "1", ex=seconds)
    return None


def _format_seconds(total_seconds: int) -> str:
    minutes, seconds = divmod(max(0, int(total_seconds)), 60)
    return f"{minutes}m {seconds}s" if minutes else f"{seconds}s"


def _release(user_id: int):
    """Passed as `on_finish` to a View so it can free the active-game
    slot itself the moment a game actually ends (win, loss, give up, or
    timeout), without commands.py needing to know when that happens."""
    _active_users.discard(user_id)


# --- /minesweeper --------------------------------------------------------

_DIFFICULTY_CHOICES = [
    app_commands.Choice(name=name.capitalize(), value=name)
    for name in MINESWEEPER_DIFFICULTIES
]


@app_commands.command(name="minesweeper", description="Play a round of Minesweeper for coins")
@app_commands.describe(difficulty="More mines = harder, but pays more")
@app_commands.choices(difficulty=_DIFFICULTY_CHOICES)
async def minesweeper_cmd(interaction: discord.Interaction, difficulty: app_commands.Choice[str] = None):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish (or give up on) your current game first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Games aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    remaining = await _check_cooldown(redis_client, "minesweeper", interaction.user.id, MINESWEEPER_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still catching your breath. Try again in {_format_seconds(remaining)}.")
        return

    diff_name = difficulty.value if difficulty else "easy"
    diff = MINESWEEPER_DIFFICULTIES[diff_name]
    board = minesweeper.generate_board(MINESWEEPER_GRID_WIDTH, MINESWEEPER_GRID_HEIGHT, diff["mines"])

    _active_users.add(interaction.user.id)
    view = MinesweeperView(
        owner_id=interaction.user.id,
        board=board,
        reward=diff["reward"],
        difficulty_label=diff_name,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
    )
    embed = discord.Embed(
        title=f"💣 Minesweeper — {diff_name.capitalize()}",
        description=(
            f"{diff['mines']} mines hidden in a {MINESWEEPER_GRID_WIDTH}x{MINESWEEPER_GRID_HEIGHT} grid.\n"
            f"Clear every safe cell to win **{diff['reward']:,}** coins. Use Flag mode to mark suspected mines."
        ),
        color=discord.Color.blurple(),
    )
    message = await interaction.followup.send(embed=embed, view=view)
    view.message = message


# --- /sokoban ------------------------------------------------------------

@app_commands.command(name="sokoban", description="Push boxes onto targets to solve a Sokoban puzzle for coins")
@app_commands.describe(level=f"Level number, 1 (easiest) to {len(LEVELS)} (hardest)")
async def sokoban_cmd(interaction: discord.Interaction, level: app_commands.Range[int, 1, len(LEVELS)] = 1):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish (or give up on) your current game first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Games aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    remaining = await _check_cooldown(redis_client, "sokoban", interaction.user.id, SOKOBAN_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still catching your breath. Try again in {_format_seconds(remaining)}.")
        return

    _active_users.add(interaction.user.id)
    view = SokobanView(
        owner_id=interaction.user.id,
        level_index=level - 1,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
    )
    message = await interaction.followup.send(embed=view.embed(), view=view)
    view.message = message


# --- /memory ---------------------------------------------------------

@app_commands.command(name="memory", description="Flip cards to find matching pairs for coins")
async def memory_cmd(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish (or give up on) your current game first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Games aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    remaining = await _check_cooldown(redis_client, "memory", interaction.user.id, MEMORY_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still catching your breath. Try again in {_format_seconds(remaining)}.")
        return

    _active_users.add(interaction.user.id)
    view = MemoryView(
        owner_id=interaction.user.id,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
    )
    embed = view.embed()
    embed.description = "Flip two cards at a time. Find all 8 pairs to win coins."
    message = await interaction.followup.send(embed=embed, view=view)
    view.message = message


# --- /trivia -----------------------------------------------------------

class _TriviaAnswerButton(discord.ui.Button):
    """Trivia doesn't need a full View class in views.py -- the whole
    question resolves in one response, so the answer buttons and their
    resolution logic live right here next to the command that creates
    them (mirrors how gambling/commands.py's instant-resolve games work,
    just with buttons instead of command parameters since the choices
    aren't known until a random question is picked)."""

    def __init__(self, index: int, label: str):
        super().__init__(style=discord.ButtonStyle.secondary, label=label)
        self.choice_index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.resolve(interaction, self.choice_index)


class _TriviaView(discord.ui.View):
    def __init__(self, owner_id: int, question, redis_client, guild_id: int, on_finish=None):
        super().__init__(timeout=TRIVIA_VIEW_TIMEOUT_SECONDS)
        self.owner_id = owner_id
        self.question = question
        self.redis_client = redis_client
        self.guild_id = guild_id
        self.on_finish = on_finish
        self.resolved = False
        self.message: discord.Message | None = None
        for i, choice in enumerate(question.choices):
            self.add_item(_TriviaAnswerButton(i, choice))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your question.", ephemeral=True)
            return False
        return True

    def _disable_all(self) -> None:
        for item in self.children:
            item.disabled = True

    def _finish(self) -> None:
        self.resolved = True
        if self.on_finish is not None:
            self.on_finish()

    async def resolve(self, interaction: discord.Interaction, choice_index: int) -> None:
        if self.resolved:
            await interaction.response.defer()
            return
        self._finish()
        self._disable_all()

        correct = choice_index == self.question.correct_index
        if correct:
            awarded = await payout.pay_out(self.redis_client, self.owner_id, self.guild_id, self.question.reward())
            embed = discord.Embed(
                title="✅ Correct!",
                description=f"You earned **{awarded:,}** coins." if awarded else "Correct, but no payout available right now.",
                color=discord.Color.green(),
            )
        else:
            correct_answer = self.question.choices[self.question.correct_index]
            embed = discord.Embed(
                title="❌ Wrong.",
                description=f"The correct answer was **{correct_answer}**.",
                color=discord.Color.red(),
            )
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self) -> None:
        self._finish()
        self._disable_all()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


@app_commands.command(name="trivia", description="Answer a trivia question for coins")
async def trivia_cmd(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish (or give up on) your current game first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Games aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    remaining = await _check_cooldown(redis_client, "trivia", interaction.user.id, TRIVIA_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still catching your breath. Try again in {_format_seconds(remaining)}.")
        return

    question = trivia.pick_question()
    _active_users.add(interaction.user.id)
    view = _TriviaView(
        owner_id=interaction.user.id,
        question=question,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
    )
    embed = discord.Embed(
        title=f"❓ Trivia ({question.difficulty.capitalize()}) — {question.reward():,} coins",
        description=question.question,
        color=discord.Color.blurple(),
    )
    message = await interaction.followup.send(embed=embed, view=view)
    view.message = message


# --- /simon --------------------------------------------------------------

@app_commands.command(name="simon", description="Repeat the growing color sequence for coins")
async def simon_cmd(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish (or give up on) your current game first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Games aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    remaining = await _check_cooldown(redis_client, "simon", interaction.user.id, SIMON_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still catching your breath. Try again in {_format_seconds(remaining)}.")
        return

    _active_users.add(interaction.user.id)
    view = SimonView(
        owner_id=interaction.user.id,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
    )
    message = await interaction.followup.send(embed=view.status_embed("Get ready..."), view=view)
    view.message = message
    await view.start()


# --- /wordle ---------------------------------------------------------------

@app_commands.command(name="wordle", description="Guess the 5-letter word in 6 tries for coins")
@app_commands.describe(coloredbg="Do you want the text to have colored backgrounds? [HIGHLY EXPERIMENTAL, MIGHT LOOK BAD]")
async def wordle_cmd(interaction: discord.Interaction, coloredbg: bool = False):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish (or give up on) your current game first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Games aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    remaining = await _check_cooldown(redis_client, "wordle", interaction.user.id, WORDLE_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still catching your breath. Try again in {_format_seconds(remaining)}.")
        return

    secret = wordle.pick_word()
    _active_users.add(interaction.user.id)
    view = WordleView(
        owner_id=interaction.user.id,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        secret=secret,
        coloredbg=coloredbg,
        on_finish=lambda: _release(interaction.user.id),
    )
    message = await interaction.followup.send(embed=view.embed(), view=view)
    view.message = message


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as economy.commands."""
    tree.add_command(minesweeper_cmd)
    tree.add_command(sokoban_cmd)
    tree.add_command(memory_cmd)
    tree.add_command(trivia_cmd)
    tree.add_command(simon_cmd)
    tree.add_command(wordle_cmd)
