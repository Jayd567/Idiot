"""Personal progressive transaction tax: the tax rate on a coin-moving
action is a function of the TRANSACTING player's own current Redis
wallet balance, not any server-wide wealth approximation -- a player who
has stacked up a big wallet pays a bigger cut on the way out than
someone starting from near zero, wherever the transaction happens to be.

Three flat brackets (see config.py's TAX_BRACKET_LOW/HIGH and
TAX_RATE_LOW/MID/HIGH), not a linear interpolation:
    balance <  TAX_BRACKET_LOW                      -> TAX_RATE_LOW
    TAX_BRACKET_LOW <= balance <= TAX_BRACKET_HIGH   -> TAX_RATE_MID
    balance >  TAX_BRACKET_HIGH                      -> TAX_RATE_HIGH
"""
from . import inventory
from .items import OFFSHORE_ACCOUNT
from .config import (
    TAX_BRACKET_LOW,
    TAX_BRACKET_HIGH,
    TAX_RATE_LOW,
    TAX_RATE_MID,
    TAX_RATE_HIGH,
    OFFSHORE_ACCOUNT_TAX_REDUCTION_FRACTION,
)


def _rate_for_balance(balance: int) -> float:
    if balance < TAX_BRACKET_LOW:
        return TAX_RATE_LOW
    if balance <= TAX_BRACKET_HIGH:
        return TAX_RATE_MID
    return TAX_RATE_HIGH


async def compute_tax_rate(redis_client, user_id: int) -> float:
    """This player's current effective tax rate: their bracket off their
    live wallet balance, then cut by OFFSHORE_ACCOUNT_TAX_REDUCTION_FRACTION
    on top of that if they own an Offshore Account (a multiplicative
    reduction off the bracket rate, not a rate override)."""
    # Imported here (not at module scope) to avoid a wallet<->taxes
    # import cycle -- wallet.py never needs anything from taxes.py.
    from . import wallet

    balance = await wallet.get_balance(redis_client, user_id)
    rate = _rate_for_balance(balance)

    owned = await inventory.get_inventory(redis_client, user_id)
    if owned.get(OFFSHORE_ACCOUNT, 0) >= 1:
        rate *= (1 - OFFSHORE_ACCOUNT_TAX_REDUCTION_FRACTION)
    return rate


async def apply_tax(redis_client, user_id: int, gross_amount: int) -> tuple[int, int]:
    """Splits `gross_amount` into (net_amount, tax_amount) using
    `user_id`'s current personal tax rate. Pure calculation (beyond the
    wallet/inventory reads above), no other side effects -- the caller is
    responsible for actually depositing the tax portion to the treasury
    (treasury.deposit_to_treasury) and crediting the net portion wherever
    it's going. Every coin taken here as tax must land back in the
    treasury to keep the fixed-supply invariant intact -- never dropped,
    never sent anywhere else."""
    rate = await compute_tax_rate(redis_client, user_id)
    tax = int(round(gross_amount * rate))
    tax = max(0, min(tax, gross_amount))
    return gross_amount - tax, tax
