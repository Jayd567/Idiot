"""Pure logic for /restaurant order: place_order() bridges into economy/'s
wallet/treasury (debit for the item, credit back on a free meal, debit
again -- capped at whatever's left -- on a hospital bill). No discord.py
here, same separation as crypto/portfolio.py and meme/portfolio.py.

Ordering IS eating here -- there's no separate /eat step or made-up
snack menu. Every item's ITEM_BUFF_PROFILES entry (see config.py) is
applied right after a successful, non-choked order: "gambling" items
activate a timed Food Boost (gambling wins only), "energy" items
activate a timed Energy Boost (/work/beg/crime/mini-game/activity
payouts only), "none" items do nothing beyond the flavor text. A choked
order skips the buff entirely -- you didn't get to finish the meal.

Deliberately DOES NOT touch economy.quotas -- an order is a pure sink
(like a /shop purchase), not a faucet claim, so it's never scaled by the
dynamic economy scalar.
"""
import random
from dataclasses import dataclass

from idiot.features.economy import wallet as economy_wallet
from idiot.features.economy import treasury as economy_treasury
from idiot.features.economy import buffs as economy_buffs

from .config import RESTAURANT_MENUS, ITEM_BUFF_PROFILES, CHOKE_CHANCE, HOSPITAL_BILL_MIN, HOSPITAL_BILL_MAX, FREE_MEAL_CHANCE

BONELESS_WINGS_ITEM = "Boneless Wings"


@dataclass
class OrderResult:
    outcome: str  # "unknown_item", "insufficient_funds", "success", "free_meal", "choked"
    restaurant: str = ""
    item: str = ""
    price: int = 0
    refund: int = 0
    bill: int = 0
    buff_kind: str = "none"  # "gambling", "energy", or "none"
    buff_duration_seconds: int = 0


async def _apply_item_buff(redis_client, user_id: int, item: str) -> tuple[str, int]:
    """Activates whichever buff `item`'s profile carries (if any) and
    returns (kind, duration_seconds) so the caller can relay it to the
    player -- "none"/0 if the item has no buff."""
    profile = ITEM_BUFF_PROFILES.get(item)
    if profile is None or profile.kind == "none":
        return "none", 0
    if profile.kind == "gambling":
        await economy_buffs.activate_food_boost(redis_client, user_id, profile.boost_fraction, profile.max_bonus, profile.duration_seconds)
    elif profile.kind == "energy":
        await economy_buffs.activate_energy_boost(redis_client, user_id, profile.boost_fraction, profile.max_bonus, profile.duration_seconds)
    return profile.kind, profile.duration_seconds


async def place_order(redis_client, user_id: int, guild_id: int, restaurant: str, item: str) -> OrderResult:
    menu = RESTAURANT_MENUS.get(restaurant)
    if menu is None or item not in menu:
        return OrderResult(outcome="unknown_item", restaurant=restaurant, item=item)

    price = menu[item]

    debited = await economy_wallet.debit_wallet(redis_client, user_id, price)
    if not debited:
        return OrderResult(outcome="insufficient_funds", restaurant=restaurant, item=item, price=price)

    await economy_treasury.deposit_to_treasury(redis_client, price)

    if item == BONELESS_WINGS_ITEM and random.random() < CHOKE_CHANCE:
        bill = random.randint(HOSPITAL_BILL_MIN, HOSPITAL_BILL_MAX)
        balance = await economy_wallet.get_balance(redis_client, user_id)
        actual_bill = min(bill, balance)
        if actual_bill > 0:
            await economy_wallet.debit_wallet(redis_client, user_id, actual_bill)
            await economy_treasury.deposit_to_treasury(redis_client, actual_bill)
        return OrderResult(outcome="choked", restaurant=restaurant, item=item, price=price, bill=actual_bill)

    buff_kind, buff_duration = await _apply_item_buff(redis_client, user_id, item)

    if random.random() < FREE_MEAL_CHANCE:
        # Capped at what the treasury can actually cover, same "cap,
        # don't reject" spirit as crypto.portfolio.sell's payout capping
        # -- if the treasury's dry, the refund just doesn't happen rather
        # than crediting coins that were never withdrawn.
        available = await economy_treasury.get_treasury_balance(redis_client)
        refund = min(price, max(0, available))
        if refund > 0 and await economy_treasury.withdraw_from_treasury(redis_client, refund):
            await economy_wallet.credit_wallet(redis_client, user_id, refund)
            return OrderResult(
                outcome="free_meal", restaurant=restaurant, item=item, price=price, refund=refund,
                buff_kind=buff_kind, buff_duration_seconds=buff_duration,
            )

    return OrderResult(
        outcome="success", restaurant=restaurant, item=item, price=price,
        buff_kind=buff_kind, buff_duration_seconds=buff_duration,
    )
