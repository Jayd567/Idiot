"""Pure logic for /roulette -- European single-zero wheel (37 pockets,
0-36). No discord.py, no Redis. See config.py for the real, standard
payout numbers this implements.
"""
import random

_RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}


def spin() -> int:
    return random.randint(0, 36)


def color_of(number: int) -> str:
    if number == 0:
        return "green"
    return "red" if number in _RED_NUMBERS else "black"


def evaluate(bet_type: str, bet_value, result: int) -> float:
    """Returns the TOTAL RETURN multiplier for this bet against `result`.
    `bet_type` is one of "straight", "red", "black", "even", "odd".
    `bet_value` is only used for "straight" (the chosen number 0-36) and
    is ignored otherwise. 0 loses every even-money and color bet, same as
    a real wheel -- it belongs to neither color nor parity, which is
    exactly where the house edge comes from.
    """
    from .config import ROULETTE_STRAIGHT_PAYOUT, ROULETTE_EVEN_MONEY_PAYOUT

    if bet_type == "straight":
        return float(ROULETTE_STRAIGHT_PAYOUT + 1) if result == bet_value else 0.0
    if result == 0:
        return 0.0
    if bet_type == "red":
        return float(ROULETTE_EVEN_MONEY_PAYOUT + 1) if color_of(result) == "red" else 0.0
    if bet_type == "black":
        return float(ROULETTE_EVEN_MONEY_PAYOUT + 1) if color_of(result) == "black" else 0.0
    if bet_type == "even":
        return float(ROULETTE_EVEN_MONEY_PAYOUT + 1) if result % 2 == 0 else 0.0
    if bet_type == "odd":
        return float(ROULETTE_EVEN_MONEY_PAYOUT + 1) if result % 2 == 1 else 0.0
    return 0.0
