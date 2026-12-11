"""The one shared code path every mini-game uses to pay out a reward --
Minesweeper and Sokoban both call this instead of touching economy/'s
treasury/wallet/quota/tax modules directly, so there's exactly one place
to audit for "does winning a game correctly earn coins the same way
/work does."
"""
from idiot.features.economy import treasury, wallet, quotas, buffs


async def pay_out(redis_client, user_id: int, guild_id: int, base_reward: int) -> int:
    """Scales `base_reward` by the same dynamic economy scalar /work
    uses (see economy/treasury.py's get_economy_scalar()), applies an
    armed ProductivityPill if the player has one (see economy/buffs.py --
    this is what makes the pill apply to every mini-game/activity win,
    not just /work/beg/crime), then pays it out of GLOBAL_TREASURY
    through the same quota-checked, lock-protected debit /work uses.
    Returns the amount actually paid -- 0 if this server's daily quota or
    the treasury itself can't cover it right now (the game still counts
    as won, there just isn't a payout available at this exact moment)."""
    scalar = await treasury.get_economy_scalar(redis_client)
    reward = max(1, int(base_reward * scalar))
    reward = await buffs.consume_productivity_boost(redis_client, user_id, reward)
    reward = await buffs.apply_energy_boost(redis_client, user_id, reward)
    if not await quotas.try_consume_quota(redis_client, guild_id, reward):
        return 0
    if not await treasury.withdraw_from_treasury(redis_client, reward):
        return 0
    await wallet.credit_wallet(redis_client, user_id, reward)
    return reward
