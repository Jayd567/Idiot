"""Per-user holdings, and buy()/sell() -- the one bridge between crypto/'s
price simulation and economy/'s treasury/wallet. Same shape as
gambling/wagering.py: a buy debits the wallet and sinks the coins to the
treasury (exactly like placing a bet), a sell pays back out of the
treasury (exactly like a payout, capped to what the treasury can actually
cover right now). This is the ONE place in the whole feature that
actually moves coins, so it's the one place to audit for "does buying and
selling crypto keep the fixed-supply invariant intact."

Deliberately DOES NOT touch economy.quotas -- same reasoning as
gambling/wagering.py: putting your own coins into a position (or taking
them back out) isn't a faucet claim, whichever direction the price
happened to move, so it's never scaled by the dynamic economy scalar.
"""
from dataclasses import dataclass

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import wallet as economy_wallet
from idiot.features.economy import treasury as economy_treasury
from idiot.features.economy import taxes as economy_taxes

from . import prices
from .config import CRYPTO_COINS, INDEX_SYMBOL


def _is_known_symbol(symbol: str) -> bool:
    return symbol in CRYPTO_COINS or symbol == INDEX_SYMBOL


def _holding_key(user_id: int, symbol: str) -> str:
    return f"crypto:holdings:{user_id}:{symbol}"


async def get_holding(redis_client, user_id: int, symbol: str) -> float:
    raw = await redis_client.get(_holding_key(user_id, symbol))
    if raw is None:
        return 0.0
    return float(economy_atomic.to_str(raw))


async def get_portfolio(redis_client, user_id: int) -> dict[str, float]:
    """Every symbol (the 5 coins plus the index) this user holds any
    nonzero amount of."""
    holdings = {}
    for symbol in list(CRYPTO_COINS.keys()) + [INDEX_SYMBOL]:
        units = await get_holding(redis_client, user_id, symbol)
        if units > 0:
            holdings[symbol] = units
    return holdings


async def _adjust_holding(redis_client, user_id: int, symbol: str, delta: float) -> float:
    """Adds `delta` (negative to subtract) to a holding under its own
    lock, same read-then-write-under-lock model economy/atomic.py uses
    for coins -- a holding is "money" just as much as a wallet balance
    is, so it gets the same protection against two trades racing each
    other. Returns the new balance."""
    key = _holding_key(user_id, symbol)
    async with economy_atomic.lock_for(key):
        current = await get_holding(redis_client, user_id, symbol)
        new_balance = max(0.0, current + delta)
        await redis_client.set(key, str(new_balance))
        return new_balance


@dataclass
class TradeResult:
    outcome: str  # "unknown_symbol", "insufficient_funds", "no_holdings", "success"
    symbol: str = ""
    price: float = 0.0
    units: float = 0.0
    coins: int = 0  # coins spent (buy) or net coins received (sell)


async def buy(redis_client, user_id: int, guild_id: int, symbol: str, coins_to_spend: int) -> TradeResult:
    if not _is_known_symbol(symbol):
        return TradeResult(outcome="unknown_symbol")
    if coins_to_spend <= 0:
        return TradeResult(outcome="insufficient_funds", symbol=symbol)

    price = await prices.get_price(redis_client, symbol)

    debited = await economy_wallet.debit_wallet(redis_client, user_id, coins_to_spend)
    if not debited:
        return TradeResult(outcome="insufficient_funds", symbol=symbol, price=price)

    await economy_treasury.deposit_to_treasury(redis_client, coins_to_spend)

    units_bought = coins_to_spend / price
    await _adjust_holding(redis_client, user_id, symbol, units_bought)

    return TradeResult(outcome="success", symbol=symbol, price=price, units=units_bought, coins=coins_to_spend)


async def sell(redis_client, user_id: int, guild_id: int, symbol: str, units_to_sell: float) -> TradeResult:
    if not _is_known_symbol(symbol):
        return TradeResult(outcome="unknown_symbol")
    if units_to_sell <= 0:
        return TradeResult(outcome="no_holdings", symbol=symbol)

    held = await get_holding(redis_client, user_id, symbol)
    if held <= 0:
        return TradeResult(outcome="no_holdings", symbol=symbol)

    # Selling more than you hold just sells everything you have, rather
    # than erroring out -- the same "cap, don't reject" spirit as
    # gambling/wagering.py's pay_winnings capping to what the treasury
    # can afford.
    actual_units = min(units_to_sell, held)
    await _adjust_holding(redis_client, user_id, symbol, -actual_units)

    price = await prices.get_price(redis_client, symbol)
    gross = int(round(actual_units * price))

    if gross <= 0:
        return TradeResult(outcome="success", symbol=symbol, price=price, units=actual_units, coins=0)

    available = await economy_treasury.get_treasury_balance(redis_client)
    payable = min(gross, max(0, available))
    net = 0
    if payable > 0 and await economy_treasury.withdraw_from_treasury(redis_client, payable):
        net, tax = await economy_taxes.apply_tax(redis_client, user_id, payable)
        if tax:
            await economy_treasury.deposit_to_treasury(redis_client, tax)
        await economy_wallet.credit_wallet(redis_client, user_id, net)

    return TradeResult(outcome="success", symbol=symbol, price=price, units=actual_units, coins=net)
