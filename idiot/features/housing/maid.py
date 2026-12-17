"""The Robot Maid. She works 12 hours and charges for 12, doing one of up to
three chores at a time. Guarding and the garden/tool bonuses are checked
when they matter (see store.py); looking after the pet and paying the bills
happen on her rounds, every ten minutes (tick())."""
import asyncio
import logging
import time

from idiot.features.economy import atomic
from idiot.features.pets import care

from . import rules, store
from .config import CHORES, MAID_CHORE_SLOTS
from .store import MAIDS_KEY, Refused

ROUNDS_SECONDS = 600
state = rules.maid_state
NEEDS = {"garden": "greenhouse", "tools": "toolshed"}


async def set_chores(redis_client, user_id: int, chores: list[str], now: float) -> store.House:
    if len(chores) > MAID_CHORE_SLOTS:
        raise Refused(f"She can take up to {MAID_CHORE_SLOTS} chores.")
    if len(set(chores)) != len(chores):
        raise Refused("Pick different chores.")
    async with store._lock(user_id):
        house = await store._require(redis_client, user_id, now)
        if "maid" not in house.upgrades:
            raise Refused("You don't have a Robot Maid (/house upgrade).")
        for chore in chores:
            if chore not in CHORES:
                raise Refused("Pick chores from the list.")
            needed = NEEDS.get(chore)
            if needed and needed not in house.upgrades:
                raise Refused(f"\"{CHORES[chore]}\" needs a {needed} first.")
        house.chores = list(chores)
        await store._save(redis_client, user_id, house)
        return house


async def tick(redis_client, now: float) -> None:
    """One round of chores for every maid."""
    for raw in await redis_client.smembers(MAIDS_KEY):
        user_id = int(atomic.to_str(raw))
        house = await store.get(redis_client, user_id, now)
        if house is None or "maid" not in house.upgrades:
            await redis_client.srem(MAIDS_KEY, str(user_id))
            continue
        chore = house.maid_on(now)
        if chore == "pet":
            await care.tend(redis_client, user_id, time.time())
        elif chore == "bills" and house.debt:
            try:
                await store.pay_tax(redis_client, user_id, now)
            except Refused:
                pass


async def run(logger: logging.Logger) -> None:
    while True:
        try:
            redis_client = await atomic.get_redis()
            if redis_client is not None:
                await tick(redis_client, time.time())
        except Exception:
            logger.exception("Robot Maid rounds failed")
        await asyncio.sleep(ROUNDS_SECONDS)
