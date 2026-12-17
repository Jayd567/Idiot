"""The /tutorial steps. Pure: what each step is, which command finishes it,
and the words."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    how: str
    reward: int
    commands: tuple[str, ...]  # qualified command names that can finish it


GAMES = ("trivia", "wordle", "minesweeper", "memory", "simon", "sokoban")

STEPS = [
    Step("work", "Work a shift", "Use `/work`. You can work every 30 minutes.", 400, ("work",)),
    Step("game", "Play a quick game", "Try `/trivia` or `/wordle`. Wins pay coins.", 300, GAMES),
    Step("shovel", "Buy a Shovel", "Use `/shop buy` and pick the Shovel (800 coins).", 200, ("shop buy",)),
    Step("dig", "Go digging", "Use `/dig` and pick a spot.", 300, ("dig",)),
    Step("bank", "Save some coins", "Use `/bank deposit`. The bank is safe from /rob and pays interest.",
         200, ("bank deposit",)),
    Step("pet", "Adopt a pet", "Use `/pet adopt`. A Dog or Cat is 150 coins.", 200, ("pet adopt",)),
]
BY_ID = {step.id: step for step in STEPS}
FINISH_BONUS = 1_000

WHERE_NEXT = (
    "🎣 **Fishing**: buy a Fishing Rod (1,000) in `/shop buy` and bait with `/tacklebox buy`, then `/fish`.\n"
    "🔫 **Hunting and farming**: a Hunting Rifle or Farming Hoe from `/shop buy`, then `/hunt` or `/farm`.\n"
    "🏭 **Factories**: `/factory build` (7,500) makes crates while you're away.\n"
    "🏠 **Houses**: `/house market` shows prices; `/house buy` when you're ready.\n"
    "📈 **Investing**: `/crypto` and `/meme`.\n"
    "🐾 **Your pet**: keep it happy with `/pet care`."
)


def step_for(command_name: str) -> Step | None:
    return next((step for step in STEPS if command_name in step.commands), None)


def next_step(done: set[str]) -> Step | None:
    return next((step for step in STEPS if step.id not in done), None)
