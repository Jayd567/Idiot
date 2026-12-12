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
from idiot.features.economy import price_impact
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


async def get_total_value(redis_client, user_id: int) -> float:
    """What selling everything would bring in, before tax."""
    total = 0.0
    for symbol, units in (await get_portfolio(redis_client, user_id)).items():
        legs = await prices.get_trade_legs(redis_client, user_id, symbol, "sell")
        total += price_impact.trade_value(legs, units, "sell")
    return total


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
    outcome: str  # "unknown_symbol", "insufficient_funds", "no_holdings", "impact_limit", "too_small", "treasury_dry", "success"
    symbol: str = ""
    price: float = 0.0  # average price per unit
    units: float = 0.0
    coins: int = 0  # coins spent (buy) or net coins received (sell)
    old_price: float = 0.0
    new_price: float = 0.0
    max_coins: int = 0  # on a refused buy, the most that would be allowed
    limited: bool = False  # a sell that was cut short by the hourly limit


async def buy(redis_client, user_id: int, guild_id: int, symbol: str, coins_to_spend: int) -> TradeResult:
    if not _is_known_symbol(symbol):
        return TradeResult(outcome="unknown_symbol")
    if coins_to_spend <= 0:
        return TradeResult(outcome="insufficient_funds", symbol=symbol)

    async with prices.trade_locks(symbol):
        old_price = await prices.get_price(redis_client, symbol)
        legs = await prices.get_trade_legs(redis_client, user_id, symbol, "buy")
        max_coins = int(price_impact.trade_value(legs, price_impact.max_units(legs, "buy"), "buy"))
        if coins_to_spend > max_coins:
            return TradeResult(outcome="impact_limit", symbol=symbol, max_coins=max_coins)

        if not await economy_wallet.debit_wallet(redis_client, user_id, coins_to_spend):
            return TradeResult(outcome="insufficient_funds", symbol=symbol)
        await economy_treasury.deposit_to_treasury(redis_client, coins_to_spend)

        units = price_impact.units_for_coins(legs, coins_to_spend)
        await _adjust_holding(redis_client, user_id, symbol, units)
        await price_impact.apply_trade(redis_client, prices.MARKET, user_id, legs, units, "buy")
        new_price = await prices.get_price(redis_client, symbol)

    return TradeResult(
        outcome="success", symbol=symbol, price=coins_to_spend / units, units=units,
        coins=coins_to_spend, old_price=old_price, new_price=new_price,
    )


async def sell(redis_client, user_id: int, guild_id: int, symbol: str, units_to_sell: float) -> TradeResult:
    if not _is_known_symbol(symbol):
        return TradeResult(outcome="unknown_symbol")
    if units_to_sell <= 0:
        return TradeResult(outcome="no_holdings", symbol=symbol)

    async with prices.trade_locks(symbol):
        held = await get_holding(redis_client, user_id, symbol)
        if held <= 0:
            return TradeResult(outcome="no_holdings", symbol=symbol)

        # Asking for too much sells as much as possible rather than failing.
        wanted = min(units_to_sell, held)
        old_price = await prices.get_price(redis_client, symbol)
        legs = await prices.get_trade_legs(redis_client, user_id, symbol, "sell")
        units = min(wanted, price_impact.max_units(legs, "sell"))
        proceeds = price_impact.trade_value(legs, units, "sell")
        if units < wanted and proceeds < 1:
            return TradeResult(outcome="impact_limit", symbol=symbol)

        gross = int(proceeds)  # rounded down so a round trip can't gain a coin
        if gross < 1:
            # Worth less than a whole coin: refuse rather than take the
            # holdings and pay nothing.
            return TradeResult(outcome="too_small", symbol=symbol, units=units, price=proceeds / units)

        # Take the payout out of the treasury BEFORE touching holdings, so a
        # dry treasury refuses the sale instead of eating the coins.
        available = await economy_treasury.get_treasury_balance(redis_client)
        payable = min(gross, max(0, available))
        if payable <= 0 or not await economy_treasury.withdraw_from_treasury(redis_client, payable):
            return TradeResult(outcome="treasury_dry", symbol=symbol)

        await _adjust_holding(redis_client, user_id, symbol, -units)
        await price_impact.apply_trade(redis_client, prices.MARKET, user_id, legs, units, "sell")
        new_price = await prices.get_price(redis_client, symbol)

        net, tax = await economy_taxes.apply_tax(redis_client, user_id, payable)
        if tax:
            await economy_treasury.deposit_to_treasury(redis_client, tax)
        await economy_wallet.credit_wallet(redis_client, user_id, net)

    return TradeResult(
        outcome="success", symbol=symbol, price=proceeds / units, units=units, coins=net,
        old_price=old_price, new_price=new_price, limited=units < wanted,
    )
