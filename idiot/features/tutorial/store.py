"""Tutorial progress in Redis. A step only counts once the bot can see it
really happened (the Shovel is in your inventory, the bank has coins), and
only after /tutorial has been opened. Rewards come out of the treasury; if
it can't pay, the step stays open and counts the next time."""
from dataclasses import dataclass

from idiot.features.economy import atomic, bank, inventory, treasury, wallet

from .steps import BY_ID, FINISH_BONUS, STEPS, Step, step_for


@dataclass
class Progress:
    started: bool
    done: set
    finished: bool


def _key(user_id: int) -> str:
    return f"tutorial:{user_id}"


def _nudged_key(user_id: int) -> str:
    return f"tutorial:nudged:{user_id}"


async def progress(redis_client, user_id: int) -> Progress:
    raw = {atomic.to_str(k) for k in await redis_client.hkeys(_key(user_id))}
    return Progress("started" in raw, {s.id for s in STEPS if s.id in raw}, "finished" in raw)


async def _happened(redis_client, user_id: int, step_id: str) -> bool:
    if step_id == "work":
        return bool(await redis_client.exists(f"economy:cooldown:work:{user_id}"))
    if step_id == "dig":
        return bool(await redis_client.exists(f"activities:cooldown:dig:{user_id}"))
    if step_id == "shovel":
        return (await inventory.get_inventory(redis_client, user_id)).get("shovel", 0) > 0
    if step_id == "bank":
        return await bank.get_balance(redis_client, user_id) > 0
    if step_id == "pet":
        return bool(await redis_client.exists(f"pets:owned:{user_id}"))
    return step_id == "game"


async def _pay(redis_client, user_id: int, coins: int) -> bool:
    if not await treasury.withdraw_from_treasury(redis_client, coins):
        return False
    await wallet.credit_wallet(redis_client, user_id, coins)
    return True


async def _complete(redis_client, user_id: int, step: Step, now: float) -> bool:
    lock = atomic.lock_for(_key(user_id))
    async with lock:
        if await redis_client.hexists(_key(user_id), step.id):
            return False
        if not await _pay(redis_client, user_id, step.reward):
            return False
        await redis_client.hset(_key(user_id), step.id, now)
        state = await progress(redis_client, user_id)
        if len(state.done) == len(STEPS) and not state.finished and await _pay(redis_client, user_id, FINISH_BONUS):
            await redis_client.hset(_key(user_id), "finished", now)
        return True


async def start(redis_client, user_id: int, now: float) -> list[Step]:
    """Opens the tutorial (once) and credits any step you've clearly already
    done. Returns the steps credited just now."""
    await redis_client.hsetnx(_key(user_id), "started", now)
    credited = []
    for step_id in ("shovel", "bank", "pet"):
        if await _happened(redis_client, user_id, step_id) and await _complete(redis_client, user_id, BY_ID[step_id], now):
            credited.append(BY_ID[step_id])
    return credited


async def on_command(redis_client, user_id: int, command_name: str, now: float) -> list[Step]:
    """Called after every slash command. Returns the steps it finished."""
    step = step_for(command_name)
    if step is None:
        return []
    state = await progress(redis_client, user_id)
    if not state.started or step.id in state.done:
        return []
    if not await _happened(redis_client, user_id, step.id):
        return []
    return [step] if await _complete(redis_client, user_id, step, now) else []


async def should_nudge(redis_client, user_id: int) -> bool:
    """True exactly once per player, unless they've already found /tutorial."""
    if await redis_client.hexists(_key(user_id), "started"):
        return False
    return bool(await redis_client.set(_nudged_key(user_id), "1", nx=True))
