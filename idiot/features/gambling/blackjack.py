"""Pure logic for /blackjack -- standard rules, single 52-card shoe per
hand, dealer stands on all 17s (hard or soft -- the simplified variant),
natural blackjack pays 3:2, Double Down supported (no split, no
insurance, no surrender). No discord.py, no Redis; views.py wires this
into a discord.ui.View.
"""
import random
from dataclasses import dataclass, field

from .config import BLACKJACK_DEALER_STAND_ON

_RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
_SUITS = ["♠", "♥", "♦", "♣"]


def new_shoe() -> list[tuple[str, str]]:
    """A single freshly-shuffled 52-card deck -- "shoe" is just the name
    for "the stack of cards this one hand deals from", no replacement
    happens within a hand (matches a real single-deck table)."""
    shoe = [(rank, suit) for rank in _RANKS for suit in _SUITS]
    random.shuffle(shoe)
    return shoe


def card_label(card: tuple[str, str]) -> str:
    rank, suit = card
    return f"{rank}{suit}"


def hand_value(cards: list[tuple[str, str]]) -> int:
    """Best total <= 21 if achievable (soft-ace handling: each ace counts
    as 11 unless that would bust the hand, in which case it drops to 1,
    repeated as needed for multiple aces)."""
    total = 0
    aces = 0
    for rank, _ in cards:
        if rank == "A":
            aces += 1
            total += 11
        elif rank in ("J", "Q", "K"):
            total += 10
        else:
            total += int(rank)
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total


def is_soft(cards: list[tuple[str, str]]) -> bool:
    """True if this hand's best total is still counting an ace as 11."""
    total = 0
    aces = 0
    for rank, _ in cards:
        if rank == "A":
            aces += 1
            total += 11
        elif rank in ("J", "Q", "K"):
            total += 10
        else:
            total += int(rank)
    hard_total = total
    soft_aces = aces
    while hard_total > 21 and soft_aces > 0:
        hard_total -= 10
        soft_aces -= 1
    return soft_aces > 0


def is_blackjack(cards: list[tuple[str, str]]) -> bool:
    return len(cards) == 2 and hand_value(cards) == 21


@dataclass
class BlackjackHand:
    shoe: list = field(default_factory=new_shoe)
    player: list = field(default_factory=list)
    dealer: list = field(default_factory=list)
    doubled: bool = False

    def deal_initial(self) -> None:
        self.player = [self.shoe.pop(), self.shoe.pop()]
        self.dealer = [self.shoe.pop(), self.shoe.pop()]

    def player_hit(self) -> None:
        self.player.append(self.shoe.pop())

    def player_total(self) -> int:
        return hand_value(self.player)

    def dealer_total(self) -> int:
        return hand_value(self.dealer)

    def player_busted(self) -> bool:
        return self.player_total() > 21

    def dealer_busted(self) -> bool:
        return self.dealer_total() > 21

    def player_blackjack(self) -> bool:
        return is_blackjack(self.player)

    def dealer_blackjack(self) -> bool:
        return is_blackjack(self.dealer)

    def double_down(self) -> None:
        self.doubled = True
        self.player.append(self.shoe.pop())

    def play_dealer(self) -> None:
        """Dealer hits until reaching BLACKJACK_DEALER_STAND_ON or busting
        -- stands on ALL 17s (hard or soft) per this bot's simplified
        rule set, so a soft 17 is a stand, not a hit."""
        while self.dealer_total() < BLACKJACK_DEALER_STAND_ON:
            self.dealer.append(self.shoe.pop())

    def outcome(self) -> str:
        """One of "player_blackjack", "push_blackjack", "player_bust",
        "dealer_bust", "player_win", "dealer_win", "push" -- call only
        after the hand is fully resolved (player stood/busted/doubled AND
        dealer has played, or player got a natural on the deal)."""
        player_bj = self.player_blackjack()
        dealer_bj = self.dealer_blackjack()
        if player_bj or dealer_bj:
            if player_bj and dealer_bj:
                return "push_blackjack"
            return "player_blackjack" if player_bj else "dealer_win"
        if self.player_busted():
            return "player_bust"
        if self.dealer_busted():
            return "dealer_bust"
        pt, dt = self.player_total(), self.dealer_total()
        if pt > dt:
            return "player_win"
        if dt > pt:
            return "dealer_win"
        return "push"
