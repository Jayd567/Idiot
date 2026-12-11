"""/crime: pick a specific crime and take a real gamble on it. A success
pays out of GLOBAL_TREASURY exactly like any other faucet (/work, /beg,
a mini-game win) -- same dynamic economy scalar, same regional quota. A
failure fines a fraction of the player's OWN wallet balance into the
treasury, the same sink shape as a failed /rob (except here there's no
victim -- you're just caught).

One shared cooldown across every crime type (CRIME_COOLDOWN_SECONDS in
config.py) -- picking a different crime than last time doesn't dodge it.

Each crime sits on a rough risk/reward curve: petty crimes are safe and
pay little, serious crimes pay a lot but fail more often and cost more
when they do. These numbers (CRIME_DEFINITIONS below) are structural,
like economy/items.py's catalog -- not simple per-crime env vars.
Retune them directly in this file if the balance ever needs adjusting.
"""
import random
from dataclasses import dataclass

from . import wallet, treasury, quotas, buffs
from .config import CRIME_COOLDOWN_SECONDS


@dataclass(frozen=True)
class CrimeDefinition:
    label: str
    success_chance: float
    min_reward: int
    max_reward: int
    # On a failed attempt, the fine is a random fraction of the player's
    # OWN current wallet balance, drawn uniformly from this range -- same
    # idea as /rob's ROB_FAILURE_FINE_FRACTION, just per-crime here.
    fine_min_fraction: float
    fine_max_fraction: float


# Ordered roughly low-risk/low-reward to high-risk/high-reward -- purely
# for readability, the dict itself doesn't care about order.
CRIME_DEFINITIONS: dict[str, CrimeDefinition] = {
    "trespassing":    CrimeDefinition("Trespassing",       0.80,   5,  15, 0.03, 0.08),
    "vandalism":      CrimeDefinition("Vandalism",         0.75,   8,  20, 0.05, 0.10),
    "shoplifting":    CrimeDefinition("Shoplifting",       0.70,  10,  25, 0.05, 0.12),
    "pickpocketing":  CrimeDefinition("Pickpocketing",     0.65,  15,  35, 0.08, 0.15),
    "piracy":         CrimeDefinition("Piracy",            0.60,  20,  45, 0.08, 0.15),
    "tax_evasion":    CrimeDefinition("Tax Evasion",       0.55,  40,  90, 0.12, 0.20),
    "identity_theft": CrimeDefinition("Identity Theft",    0.50,  45, 100, 0.15, 0.22),
    "drug_dealing":   CrimeDefinition("Drug Dealing",      0.50,  50, 110, 0.15, 0.22),
    "hacking":        CrimeDefinition("Hacking",           0.45,  55, 120, 0.15, 0.25),
    "gta":            CrimeDefinition("Grand Theft Auto",  0.40,  70, 150, 0.18, 0.28),
    "assault":        CrimeDefinition("Assault",           0.40,  60, 130, 0.20, 0.30),
    "arson":          CrimeDefinition("Arson",             0.35,  80, 170, 0.20, 0.30),
    "bank_robbery":   CrimeDefinition("Bank Robbery",      0.25, 150, 350, 0.25, 0.35),
    "murder":         CrimeDefinition("Murder",            0.20, 200, 400, 0.30, 0.40),
}

_SUCCESS_FLAVOR = [
    "You pulled it off clean.",
    "Nobody saw a thing.",
    "In and out, no witnesses.",
    "Smooth as silk.",
    "You got away with it.",
]
_FAIL_FLAVOR = [
    "You got caught red-handed.",
    "Someone called the cops.",
    "It all went sideways.",
    "You tripped the alarm.",
    "Busted.",
]


@dataclass
class CrimeResult:
    # "unknown_crime", "cooldown", "success", "success_no_payout", "failure"
    outcome: str
    crime_label: str = ""
    amount: int = 0  # coins earned (success) or fined (failure); 0 otherwise
    cooldown_remaining: int = 0
    flavor: str = ""


def _cooldown_key(user_id: int) -> str:
    return f"economy:cooldown:crime:{user_id}"


async def attempt_crime(redis_client, user_id: int, guild_id: int, crime_key: str) -> CrimeResult:
    definition = CRIME_DEFINITIONS.get(crime_key)
    if definition is None:
        return CrimeResult(outcome="unknown_crime")

    cooldown_key = _cooldown_key(user_id)
    ttl = await redis_client.ttl(cooldown_key)
    if ttl and ttl > 0:
        return CrimeResult(outcome="cooldown", cooldown_remaining=ttl, crime_label=definition.label)

    # Starts on the attempt itself, win or lose -- same reasoning as
    # /rob: a busted attempt shouldn't be free to instantly retry (with
    # this crime or a different one), or the cooldown wouldn't mean
    # anything.
    await redis_client.set(cooldown_key, "1", ex=CRIME_COOLDOWN_SECONDS)

    if random.random() < definition.success_chance:
        base_reward = random.randint(definition.min_reward, definition.max_reward)
        scalar = await treasury.get_economy_scalar(redis_client)
        reward = max(1, int(base_reward * scalar))
        reward = await buffs.consume_productivity_boost(redis_client, user_id, reward)
        reward = await buffs.apply_energy_boost(redis_client, user_id, reward)

        # Same two "the network can't actually cover this right now"
        # cases games/payout.py's pay_out() handles -- the crime itself
        # still succeeded (no fine), there just isn't a payout available
        # at this exact moment.
        if not await quotas.try_consume_quota(redis_client, guild_id, reward):
            return CrimeResult(
                outcome="success_no_payout", crime_label=definition.label,
                flavor="You pulled it off, but this server's daily faucet quota is tapped out right now.",
            )
        if not await treasury.withdraw_from_treasury(redis_client, reward):
            return CrimeResult(
                outcome="success_no_payout", crime_label=definition.label,
                flavor="You pulled it off, but the treasury's running dry right now.",
            )

        await wallet.credit_wallet(redis_client, user_id, reward)
        return CrimeResult(
            outcome="success", crime_label=definition.label, amount=reward,
            flavor=random.choice(_SUCCESS_FLAVOR),
        )

    balance = await wallet.get_balance(redis_client, user_id)
    fine_fraction = random.uniform(definition.fine_min_fraction, definition.fine_max_fraction)
    fine = min(balance, max(0, int(balance * fine_fraction)))
    if fine > 0:
        debited = await wallet.debit_wallet(redis_client, user_id, fine)
        if debited:
            await treasury.deposit_to_treasury(redis_client, fine)
        else:
            # Balance moved between our read and the debit (rare) --
            # simplest to just treat it as a fine-free bust.
            fine = 0
    return CrimeResult(
        outcome="failure", crime_label=definition.label, amount=fine,
        flavor=random.choice(_FAIL_FLAVOR),
    )
