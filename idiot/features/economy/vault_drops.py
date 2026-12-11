"""Algorithmic vault stimulus: if the global treasury runs dry (players
have pulled/hoarded it all out of circulation), periodically release a
slice of the frozen Stabilization Vault back into circulation so faucets
don't just permanently stop paying out. Runs as a background loop,
started once from main.py's on_ready alongside the other background
tasks.

Same loop tick also records a scalar-history snapshot (see
treasury.py's record_scalar_snapshot()/get_scalar_trend()) -- piggybacking
on this existing interval instead of running a second background loop
just for that.
"""
import asyncio

from . import atomic, treasury
from .config import (
    VAULT_DROP_THRESHOLD,
    VAULT_DROP_FRACTION,
    VAULT_DROP_CHECK_INTERVAL_SECONDS,
)


async def _maybe_drop(redis_client) -> int:
    """Returns the amount moved from the vault to the treasury this
    check (0 if no drop happened)."""
    async with atomic.lock_for(treasury.VAULT_LOCK_NAME):
        treasury_balance = await treasury.get_treasury_balance(redis_client)
        if treasury_balance > VAULT_DROP_THRESHOLD:
            return 0
        vault_balance = await atomic.get_int(redis_client, treasury.VAULT_KEY)
        if vault_balance <= 0:
            return 0
        drop_amount = min(vault_balance, max(1, int(vault_balance * VAULT_DROP_FRACTION)))
        debited = await atomic.try_debit(redis_client, treasury.VAULT_KEY, drop_amount)
        if not debited:
            return 0
    await treasury.deposit_to_treasury(redis_client, drop_amount)
    return drop_amount


async def start(client, log) -> None:
    """Loops forever -- caller wraps this in asyncio.create_task() and
    holds a strong reference to the task (see main.py's _background_tasks
    set)."""
    redis_client = await atomic.get_redis()
    if redis_client is None:
        log.warning("[economy] 'redis' package not installed -- vault drops disabled")
        return
    await treasury.ensure_initialized(redis_client)
    while True:
        await asyncio.sleep(VAULT_DROP_CHECK_INTERVAL_SECONDS)

        try:
            await treasury.record_scalar_snapshot(redis_client)
        except Exception:
            log.exception("[economy] Scalar snapshot failed (non-fatal, retrying next interval)")

        try:
            dropped = await _maybe_drop(redis_client)
        except Exception:
            log.exception("[economy] Vault drop check failed (non-fatal, retrying next interval)")
            continue
        if dropped <= 0:
            continue
        log.info("[economy] Vault stimulus: released %d coins from the vault into the treasury", dropped)
        message = (
            f"🏦 **Stimulus alert**: the global treasury ran low, so **{dropped:,}** coins "
            f"just got released from the frozen Stabilization Vault back into circulation. "
            f"Time to get back out there."
        )
        for guild in list(client.guilds):
            channel = guild.system_channel
            if channel is None:
                continue
            try:
                if not channel.permissions_for(guild.me).send_messages:
                    continue
                await channel.send(message)
            except Exception:
                log.exception("[economy] Failed to post vault-drop alert in guild %s (non-fatal)", guild.id)
