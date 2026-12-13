"""Pure logic for Wordle -- guess a 5-letter secret word in 6 tries, with
green/yellow/black per-letter feedback. No discord.py, no Redis; views.py
wires this into a WordleView with a Modal for guess input.
"""
import random

from .config import WORDLE_MAX_GUESSES
 
with open("wordle_word_list.txt") as word_list:
    WORDLE_WORDS = []
    for word in word_list:
        WORDLE_WORDS.append(word)

def pick_word() -> str:
    return random.choice(WORDLE_WORDS)

def evaluate(secret: str, guess: str) -> list[str]:
    """Returns a list of 5 feedback tags, one per letter of `guess`, each
    "green" (right letter, right spot), "yellow" (right letter, wrong
    spot), or "black" (not in the word, or already accounted for -- see
    the two-pass note below).

    Two-pass algorithm so duplicate letters are handled the way real
    Wordle does: e.g. secret="APPLE", guess="PAPER" -- the first P in
    guess (index 1) doesn't match secret[1]="P"... wait it does; the
    point is a letter that appears once in the secret can only ever
    match ONE letter in the guess as yellow, never two, which a naive
    single-pass `letter in secret` check would get wrong.
    """
    secret = secret.upper()
    guess = guess.upper()
    result = ["black"] * len(guess)
    remaining = list(secret)

    # Pass 1: greens first, consuming their letter from the remaining pool.
    for i, letter in enumerate(guess):
        if i < len(secret) and letter == secret[i]:
            result[i] = "green"
            remaining[i] = None

    # Pass 2: yellows, only consuming from what greens didn't already claim.
    for i, letter in enumerate(guess):
        if result[i] == "green":
            continue
        if letter in remaining:
            result[i] = "yellow"
            remaining[remaining.index(letter)] = None

    return result


def is_win(feedback: list[str]) -> bool:
    return all(tag == "green" for tag in feedback)
