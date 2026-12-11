"""Per-user holdings, and buy()/sell()/launchpad_buy() -- the bridge
between meme/'s price simulation and economy/'s treasury/wallet. Same
shape as crypto/portfolio.py, plus the slippage-fee/priority-gas logic on
top: a coin flagged volatile this tick either skims 1-10% off the trade
(scaled to how extreme the move was) or, with priority_gas=True, skips
straight past that in exchange for a flat treasury fee and a trade
guaranteed to go through. Also plugs the honeypot mechanic in on sell --
see meme.lifecycle's honeypot roll (happens once, at coin creation).

Deliberately DOES NOT touch economy.quotas -- same reasoning as
crypto/portfolio.py: putting your own coins into a position (or taking
them back out) isn't a faucet claim, so it's never scaled by the
dynamic economy scalar.
"""
import random
from dataclasses import dataclass

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import wallet as economy_wallet
from idiot.features.economy import treasury as economy_treasury
from idiot.features.economy import taxes as economy_taxes

from . import lifecycle, prices
from .config import (
    INDEX_SYMBOL, LAUNCHPAD_DISCOUNT_PRICE, PRIORITY_GAS_FEE_PCT,
    PRIORITY_GAS_FAILURE_CHANCE,
)


def _holding_key(user_id: int, symbol: str) -> str:
    return f"meme:holdings:{user_id}:{symbol}"


def _user_symbols_key(user_id: int) -> str:
    return f"meme:user_symbols:{user_id}"


async def get_holding(redis_client, user_id: int, symbol: str) -> float:
    raw = await redis_client.get(_holding_key(user_id, symbol))
    if raw is None:
        return 0.0
    return float(economy_atomic.to_str(raw))


async def get_portfolio(redis_client, user_id: int) -> dict[str, float]:
    """Every symbol this user has ever held a nonzero amount of --
    unlike crypto's fixed 5-coin dict, meme's roster changes over time,
    so which symbols to check comes from meme:user_symbols:{user_id}
    (populated by _adjust_holding below) rather than a static list."""
    raw_symbols = await redis_client.smembers(_user_symbols_key(user_id))
    holdings = {}
    for raw_symbol in raw_symbols:
        symbol = economy_atomic.to_str(raw_symbol)
        units = await get_holding(redis_client, user_id, symbol)
        if units > 0:
            holdings[symbol] = units
    return holdings


async def _adjust_holding(redis_client, user_id: int, symbol: str, delta: float) -> float:
    key = _holding_key(user_id, symbol)
    async with economy_atomic.lock_for(key):
        current = await get_holding(redis_client, user_id, symbol)
        new_balance = max(0.0, current + delta)
        await redis_client.set(key, str(new_balance))
        if new_balance > 0:
            await redis_client.sadd(_user_symbols_key(user_id), symbol)
        return new_balance


@dataclass
class TradeResult:
    outcome: str
    symbol: str = ""
    price: float = 0.0
    units: float = 0.0
    coins: int = 0
    fee_coins: int = 0
    used_priority_gas: bool = False


async def _volatility_gate(redis_client, symbol: str, priority_gas: bool) -> tuple[bool, float, bool]:
    """Returns (should_abort, fee_pct, used_priority_gas). Trades on a
    non-volatile coin are unaffected -- fee_pct is 0 and used_priority_gas
    is always False regardless of the flag, since the flag only matters
    during a volatile tick."""
    move = await prices.get_last_move(redis_client, symbol)
    if not prices.is_volatile(move):
        return False, 0.0, False

    if priority_gas:
        return False, PRIORITY_GAS_FEE_PCT, True

    if random.random() < PRIORITY_GAS_FAILURE_CHANCE:
        return True, 0.0, False

    return False, prices.slippage_fee_pct(move), False


async def buy(redis_client, user_id: int, guild_id: int, symbol: str, coins_to_spend: int, priority_gas: bool = False) -> TradeResult:
    if symbol == INDEX_SYMBOL:
        return TradeResult(outcome="unknown_symbol")
    coin = await lifecycle.load_coin(redis_client, symbol)
    if coin is None:
        return TradeResult(outcome="unknown_symbol")
    if coin.state != "live":
        return TradeResult(outcome="not_live", symbol=symbol)
    if coins_to_spend <= 0:
        return TradeResult(outcome="insufficient_funds", symbol=symbol)

    should_abort, fee_pct, used_priority_gas = await _volatility_gate(redis_client, symbol, priority_gas)
    if should_abort:
        return TradeResult(outcome="network_congestion", symbol=symbol)

    price = await prices.get_coin_price(redis_client, symbol)

    debited = await economy_wallet.debit_wallet(redis_client, user_id, coins_to_spend)
    if not debited:
        return TradeResult(outcome="insufficient_funds", symbol=symbol, price=price)

    await economy_treasury.deposit_to_treasury(redis_client, coins_to_spend)

    fee_coins = int(round(coins_to_spend * fee_pct))
    spendable = max(0, coins_to_spend - fee_coins)
    units_bought = spendable / price if price else 0.0
    await _adjust_holding(redis_client, user_id, symbol, units_bought)

    return TradeResult(
        outcome="success", symbol=symbol, price=price, units=units_bought,
        coins=coins_to_spend, fee_coins=fee_coins, used_priority_gas=used_priority_gas,
    )


async def sell(redis_client, user_id: int, guild_id: int, symbol: str, units_to_sell: float, priority_gas: bool = False) -> TradeResult:
    if symbol == INDEX_SYMBOL:
        return TradeResult(outcome="unknown_symbol")
    coin = await lifecycle.load_coin(redis_client, symbol)
    if coin is None:
        return TradeResult(outcome="unknown_symbol")
    if coin.state == "queued":
        return TradeResult(outcome="not_live", symbol=symbol)
    if units_to_sell <= 0:
        return TradeResult(outcome="no_holdings", symbol=symbol)

    held = await get_holding(redis_client, user_id, symbol)
    if held <= 0:
        return TradeResult(outcome="no_holdings", symbol=symbol)

    if coin.honeypot:
        return TradeResult(outcome="honeypot", symbol=symbol)

    should_abort, fee_pct, used_priority_gas = await _volatility_gate(redis_client, symbol, priority_gas)
    if should_abort:
        return TradeResult(outcome="network_congestion", symbol=symbol)

    actual_units = min(units_to_sell, held)
    await _adjust_holding(redis_client, user_id, symbol, -actual_units)

    price = await prices.get_coin_price(redis_client, symbol)
    gross = int(round(actual_units * price))

    if gross <= 0:
        return TradeResult(outcome="success", symbol=symbol, price=price, units=actual_units, coins=0)

    fee_coins = int(round(gross * fee_pct))
    payout_gross = max(0, gross - fee_coins)

    available = await economy_treasury.get_treasury_balance(redis_client)
    payable = min(payout_gross, max(0, available))
    net = 0
    if payable > 0 and await economy_treasury.withdraw_from_treasury(redis_client, payable):
        net, tax = await economy_taxes.apply_tax(redis_client, user_id, payable)
        if tax:
            await economy_treasury.deposit_to_treasury(redis_client, tax)
        await economy_wallet.credit_wallet(redis_client, user_id, net)
    if fee_coins > 0:
        await economy_treasury.deposit_to_treasury(redis_client, fee_coins)

    return TradeResult(
        outcome="success", symbol=symbol, price=price, units=actual_units,
        coins=net, fee_coins=fee_coins, used_priority_gas=used_priority_gas,
    )


async def launchpad_buy(redis_client, user_id: int, guild_id: int, symbol: str, coins_to_spend: int) -> TradeResult:
    coin = await lifecycle.load_coin(redis_client, symbol)
    if coin is None:
        return TradeResult(outcome="unknown_symbol")
    if coin.state != "queued":
        return TradeResult(outcome="not_queued", symbol=symbol)
    if coins_to_spend <= 0:
        return TradeResult(outcome="insufficient_funds", symbol=symbol)

    debited = await economy_wallet.debit_wallet(redis_client, user_id, coins_to_spend)
    if not debited:
        return TradeResult(outcome="insufficient_funds", symbol=symbol, price=LAUNCHPAD_DISCOUNT_PRICE)

    await economy_treasury.deposit_to_treasury(redis_client, coins_to_spend)

    units_bought = coins_to_spend / LAUNCHPAD_DISCOUNT_PRICE
    await _adjust_holding(redis_client, user_id, symbol, units_bought)

    return TradeResult(
        outcome="success", symbol=symbol, price=LAUNCHPAD_DISCOUNT_PRICE,
        units=units_bought, coins=coins_to_spend,
    )
