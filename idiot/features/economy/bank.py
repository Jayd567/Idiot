"""Personal bank: a wallet-linked savings account. Coins moved here sit
outside /rob's reach (robbery.py only ever reads wallet balance) and
outside your taxable balance (taxes.py's bracket is computed off your
wallet, not your bank) -- deliberately, the same kind of protection an
Offshore Account gives your tax rate, just built into having savings at
all.

Interest accrues lazily, not on a background loop: every read/deposit/
withdraw first calls _accrue_interest(), which computes how much time
has passed since the account's last touch and credits that many days'
worth of compound interest at ECONOMY_BANK_DAILY_INTEREST_RATE. Interest
is real new value landing in a player's bank, so -- same as any other
faucet -- it's paid out of GLOBAL_TREASURY, capped to whatever the
treasury can actually cover right now (same "pay what's available,
never mint from nothing" pattern every other faucet in this package
uses) rather than crediting coins that were never withdrawn from
anywhere.
"""
import time

from . import atomic, treasury
from .config import ECONOMY_BANK_DAILY_INTEREST_RATE

SECONDS_PER_DAY = 24 * 60 * 60


def _bank_key(user_id: int) -> str:
    return f"economy:bank:{user_id}"


async def _read_account(redis_client, user_id: int) -> tuple[int, float]:
    raw = await redis_client.hgetall(_bank_key(user_id))
    if not raw:
        return 0, time.time()
    d = {atomic.to_str(k): atomic.to_str(v) for k, v in raw.items()}
    return int(d.get("balance", 0)), float(d.get("last_accrual", time.time()))


async def _write_account(redis_client, user_id: int, balance: int, last_accrual: float) -> None:
    await redis_client.hset(_bank_key(user_id), mapping={"balance": balance, "last_accrual": last_accrual})


async def _accrue_interest(redis_client, user_id: int) -> int:
    """Caller MUST already hold lock_for(_bank_key(user_id)) -- same
    convention as atomic.py's try_debit. Returns the amount of interest
    actually credited (0 if none has accrued yet, the account is empty,
    or the treasury couldn't cover any of it)."""
    balance, last_accrual = await _read_account(redis_client, user_id)
    now = time.time()
    elapsed_days = (now - last_accrual) / SECONDS_PER_DAY

    if balance <= 0 or elapsed_days <= 0:
        await _write_account(redis_client, user_id, balance, now)
        return 0

    accrued = int(balance * ((1 + ECONOMY_BANK_DAILY_INTEREST_RATE) ** elapsed_days - 1))
    if accrued <= 0:
        # Not enough balance/elapsed time yet to round up to even 1 coin
        # -- leave last_accrual untouched so this fractional interest
        # keeps accumulating instead of being reset away.
        return 0

    available = await treasury.get_treasury_balance(redis_client)
    paid = min(accrued, max(0, available))
    if paid <= 0:
        return 0
    if not await treasury.withdraw_from_treasury(redis_client, paid):
        return 0

    await _write_account(redis_client, user_id, balance + paid, now)
    return paid


async def get_balance(redis_client, user_id: int) -> int:
    """Accrues any pending interest first, then returns the up-to-date
    bank balance."""
    async with atomic.lock_for(_bank_key(user_id)):
        await _accrue_interest(redis_client, user_id)
        balance, _ = await _read_account(redis_client, user_id)
        return balance


async def deposit_refusal(redis_client, user_id: int, amount: int) -> int | None:
    """If hot money is what stops this deposit, returns how much of the
    wallet is hot; otherwise None."""
    from . import hot

    if amount <= 0 or amount <= await hot.bankable(redis_client, user_id):
        return None
    held = await hot.get(redis_client, user_id)
    return held or None


async def deposit(redis_client, user_id: int, amount: int) -> bool:
    """Wallet -> bank. Returns False (moves nothing) if the wallet can't
    cover it, or if covering it would take hot money (see hot.py)."""
    if amount <= 0:
        return False
    from . import hot, wallet  # deferred to avoid a wallet<->bank import cycle

    if amount > await hot.bankable(redis_client, user_id):
        return False

    debited = await wallet.debit_wallet(redis_client, user_id, amount)
    if not debited:
        return False
    async with atomic.lock_for(_bank_key(user_id)):
        await _accrue_interest(redis_client, user_id)
        balance, _ = await _read_account(redis_client, user_id)
        await _write_account(redis_client, user_id, balance + amount, time.time())
    return True


async def withdraw(redis_client, user_id: int, amount: int) -> bool:
    """Bank -> wallet. Returns False (moves nothing) if the bank can't
    cover it."""
    if amount <= 0:
        return False
    from . import wallet  # deferred to avoid a wallet<->bank import cycle

    async with atomic.lock_for(_bank_key(user_id)):
        await _accrue_interest(redis_client, user_id)
        balance, _ = await _read_account(redis_client, user_id)
        if balance < amount:
            return False
        await _write_account(redis_client, user_id, balance - amount, time.time())
    await wallet.credit_wallet(redis_client, user_id, amount)
    return True


async def withdraw_up_to(redis_client, user_id: int, amount: int) -> None:
    """Bank -> wallet, as much of `amount` as there is. For fines."""
    available = await get_balance(redis_client, user_id)
    await withdraw(redis_client, user_id, min(amount, available))
