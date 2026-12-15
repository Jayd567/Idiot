"""Factory modifiers: what they can change, how strong each rarity is, and
how a set of equipped ones adds up. No discord.py, no Redis.

Every number lives in STRENGTH and CAPS. The entries in modifier_list.py
only say which lever, which rarity and which shape, so retuning never means
touching the 150 entries.
"""
from dataclasses import dataclass, fields

RARITIES = ("common", "uncommon", "rare", "legendary")

LEVERS = ("output", "quality", "wages", "supplies", "breakdowns", "repair", "tiredness", "rest", "market", "crew",
          "materials", "upgrade")
# Levers that only matter while a shift is set up or running; only these can
# carry a shift condition.
SHIFT_LEVERS = {"output", "quality", "wages", "supplies", "breakdowns", "repair", "tiredness"}
# Levers where the modifier makes a number smaller (a cost, a chance, a wait).
_REDUCES = {"wages", "supplies", "breakdowns", "repair", "rest", "upgrade"}

STRENGTH = {
    "output": (0.03, 0.05, 0.08, 0.12),
    "quality": (0.02, 0.04, 0.07, 0.10),
    "wages": (0.05, 0.08, 0.12, 0.18),
    "supplies": (0.05, 0.08, 0.12, 0.18),
    "breakdowns": (0.08, 0.14, 0.22, 0.32),
    "repair": (0.08, 0.14, 0.22, 0.30),
    "tiredness": (0, 0, 1, 1),
    "rest": (0.10, 0.18, 0.28, 0.40),
    "market": (0.08, 0.14, 0.22, 0.32),
    "crew": (0, 1, 1, 2),
    "materials": (0.08, 0.14, 0.22, 0.32),
    "upgrade": (0.04, 0.07, 0.10, 0.15),
}
LEGENDARY_TIREDNESS_REST = 0.20

# Totals across everything equipped (3 slots, or 6 in a monopoly).
CAPS = {
    "output": 0.30, "quality": 0.25, "wages": 0.40, "supplies": 0.40, "breakdowns": 0.60, "repair": 0.50,
    "tiredness": 2, "rest": 0.50, "market": 0.60, "crew": 4, "materials": 0.50, "upgrade": 0.25,
}

CONDITIONS = {"2h", "4h", "6h", "8h", "full_crew", "half_crew", "small", "medium", "large"}
_SIZES = {"small", "medium", "large"}

_LABEL = {
    "output": "output", "quality": "quality", "wages": "wages", "supplies": "supplies", "breakdowns": "breakdowns",
    "repair": "repair cost", "rest": "rest time", "market": "price impact", "materials": "material finds",
    "upgrade": "upgrade cost",
}
_CONDITION_TEXT = {
    "2h": "2 h shifts only", "4h": "4 h shifts only", "6h": "6 h shifts only", "8h": "8 h shifts only",
    "full_crew": "full crew only", "half_crew": "half crew or less only", "small": "Small factories only",
    "medium": "Medium factories only", "large": "Large factories only",
}


@dataclass(frozen=True)
class Modifier:
    id: str
    name: str
    rarity: str
    flavor: str
    lever: str
    condition: str | None = None
    drawback: str | None = None


@dataclass(frozen=True)
class Context:
    hours: int | None = None
    workers: int | None = None
    max_crew: int | None = None
    size: str | None = None


@dataclass
class Effects:
    output: float = 0.0
    quality: float = 0.0
    wages: float = 0.0
    supplies: float = 0.0
    breakdowns: float = 0.0
    repair: float = 0.0
    tiredness: float = 0.0
    rest: float = 0.0
    market: float = 0.0
    crew: float = 0.0
    materials: float = 0.0
    upgrade: float = 0.0

    def mult(self, lever: str) -> float:
        value = getattr(self, lever)
        return 1 - value if lever in _REDUCES else 1 + value


def effect_size(mod: Modifier) -> dict[str, float]:
    tier = RARITIES.index(mod.rarity)
    if mod.condition or mod.drawback:
        tier = min(tier + 1, len(RARITIES) - 1)
    sizes = {mod.lever: STRENGTH[mod.lever][tier]}
    if mod.lever == "tiredness" and tier == len(RARITIES) - 1:
        sizes["rest"] = LEGENDARY_TIREDNESS_REST
    if mod.drawback:
        sizes[mod.drawback] = -STRENGTH[mod.drawback][0]
    return sizes


def applies(mod: Modifier, ctx: Context, owner_size: str) -> bool:
    condition = mod.condition
    if condition is None:
        return True
    if condition in _SIZES:
        return owner_size == condition
    if condition.endswith("h"):
        return ctx.hours == int(condition[:-1])
    if ctx.workers is None or ctx.max_crew is None:
        return False
    if condition == "full_crew":
        return ctx.workers >= ctx.max_crew
    return ctx.workers * 2 <= ctx.max_crew  # half_crew


def _sums(equipped: list[tuple[Modifier, str]], ctx: Context) -> tuple[dict, dict]:
    gains, drawbacks = {}, {}
    for mod, owner_size in equipped:
        if not applies(mod, ctx, owner_size):
            continue
        for lever, value in effect_size(mod).items():
            target = drawbacks if value < 0 else gains
            target[lever] = target.get(lever, 0) + value
    return gains, drawbacks


def resolve(equipped: list[tuple[Modifier, str]], ctx: Context) -> Effects:
    gains, drawbacks = _sums(equipped, ctx)
    effects = Effects()
    for lever in (f.name for f in fields(Effects)):
        total = min(gains.get(lever, 0), CAPS[lever]) + drawbacks.get(lever, 0)
        setattr(effects, lever, round(total, 6))
    return effects


def capped_levers(equipped: list[tuple[Modifier, str]], ctx: Context) -> set[str]:
    gains, _ = _sums(equipped, ctx)
    return {lever for lever, total in gains.items() if total > CAPS[lever] + 1e-9}


def _effect_text(lever: str, value: float) -> str:
    if lever == "crew":
        return f"{value:+d} crew".replace("-", "−")
    if lever == "tiredness":
        return f"{-value:+d} tiredness on long shifts".replace("-", "−")
    shown = -value if lever in _REDUCES or lever == "market" else value
    sign = "+" if shown >= 0 else "−"
    return f"{sign}{abs(shown) * 100:.0f}% {_LABEL[lever]}"


def describe(mod: Modifier) -> str:
    parts = [_effect_text(lever, value) for lever, value in effect_size(mod).items()]
    text = ", ".join(parts)
    if mod.condition:
        text += f" · {_CONDITION_TEXT[mod.condition]}"
    return text
