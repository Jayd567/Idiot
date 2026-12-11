"""The one bridge between gambling/'s pure game logic and economy/'s
treasury/wallet/tax machinery. Every gambling command in commands.py goes
through exactly these two functions -- no game file talks to economy/
directly, so this is the single place that has to get the money-movement
right.

Deliberately DOES NOT touch:
  - economy.quotas   (regional daily faucet caps -- wagering your own coins
                       isn't "draining free money from the treasury", it's
                       moving your own coins around, so it doesn't count
                       against a server's daily quota)
  - economy.treasury.get_economy_scalar()
                      (the dynamic scalar scales faucet payouts like
                       /work and /beg; a wager isn't a faucet claim even
                       when it wins, so it's never scaled by it)

Still DOES touch economy.taxes -- a win is credited through the same
personal progressive tax (based on the winner's own wallet balance) as
any other coins landing in a wallet.
"""
from idiot.features.economy import wallet as economy_wallet
from idiot.features.economy import treasury as economy_treasury
from idiot.features.economy import taxes as economy_taxes
from idiot.features.economy import buffs as economy_buffs


async def place_bet(redis_client, user_id: int, guild_id: int, amount: int) -> bool:
    """Takes `amount` out of the player's wallet and sinks it to the
    treasury, up front, before the game itself is even decided. Returns
    False (and moves nothing) if the wallet can't cover it. This is the
    ONLY balance check gambling needs -- no cooldown, no quota, just
    "do you have the coins right now."
    """
    if amount <= 0:
        return False
    debited = await economy_wallet.debit_wallet(redis_client, user_id, amount)
    if not debited:
        return False
    await economy_treasury.deposit_to_treasury(redis_client, amount)
    return True


async def pay_winnings(redis_client, user_id: int, guild_id: int, gross_amount: int) -> int:
    """Pays a win out of the treasury, through the same dynamic per-server
    tax every other wallet-credit in this bot goes through, and returns
    the net amount actually credited (what the player should be told they
    won). If the treasury genuinely can't cover the gross amount (it's
    running dry -- see economy/vault_drops.py), pays out whatever the
    treasury *can* cover instead of paying nothing at all, since the bet
    was already taken up front and stiffing the player entirely on a win
    would be worse than a partial, capped payout.

    Applies an active Lucky Trinket boost AND an active Food Boost (see
    economy/buffs.py, and restaurant/'s /restaurant order) before any of
    that -- both boosts inflate the GROSS win, same as if the game itself
    had just paid out a little more, so the result still goes through the
    normal tax/treasury-cap logic below rather than being a separate
    untaxed bonus. The two stack additively if both happen to be active.
    """
    if gross_amount <= 0:
        return 0
    gross_amount = await economy_buffs.apply_lucky_boost(redis_client, user_id, gross_amount)
    gross_amount = await economy_buffs.apply_food_boost(redis_client, user_id, gross_amount)
    available = await economy_treasury.get_treasury_balance(redis_client)
    payable = min(gross_amount, max(0, available))
    if payable <= 0:
        return 0
    withdrew = await economy_treasury.withdraw_from_treasury(redis_client, payable)
    if not withdrew:
        return 0
    net, tax = await economy_taxes.apply_tax(redis_client, user_id, payable)
    if tax:
        await economy_treasury.deposit_to_treasury(redis_client, tax)
    await economy_wallet.credit_wallet(redis_client, user_id, net)
    return net


async def refund_bet(redis_client, user_id: int, guild_id: int, amount: int) -> None:
    """Reverses place_bet() exactly -- for when a wager never actually
    happened (e.g. horse racing's lobby cancelling for too few riders).
    Deliberately NOT the same code path as pay_winnings(): this is
    handing someone their own money back, not paying out a win, so no
    tax applies here -- taxing a refund would leave
    the player down coins for a bet that got called off through no fault
    of their own.
    """
    if amount <= 0:
        return
    # Same "cap to what's actually available" caution as pay_winnings --
    # in the overwhelmingly common case the treasury still holds exactly
    # these coins from moments ago, but if something else drained it in
    # between (another payout elsewhere), refund whatever it can rather
    # than refunding nothing at all.
    available = await economy_treasury.get_treasury_balance(redis_client)
    payable = min(amount, max(0, available))
    if payable <= 0:
        return
    withdrew = await economy_treasury.withdraw_from_treasury(redis_client, payable)
    if not withdrew:
        return
    await economy_wallet.credit_wallet(redis_client, user_id, payable)
