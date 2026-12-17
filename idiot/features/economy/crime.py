"""/crime: pick a specific crime and take a real gamble on it. A success
pays out of GLOBAL_TREASURY exactly like any other faucet (/work, /beg,
a mini-game win) -- same dynamic economy scalar, same regional quota. A
failure costs a fine (see fines.py), same as a failed /rob, and can put
you in debt. You can't commit another crime until you're out of it.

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

from . import fines, wallet, treasury, quotas, buffs, hot
from .config import CRIME_COOLDOWN_SECONDS


@dataclass(frozen=True)
class CrimeDefinition:
    label: str
    success_chance: float
    min_reward: int
    max_reward: int
    # On a failed attempt, the fine is this fraction of everything the
    # player owns, or fine_min coins if that's bigger. See fines.py.
    fine_fraction: float
    fine_min: int


# Ordered roughly low-risk/low-reward to high-risk/high-reward -- purely
# for readability, the dict itself doesn't care about order.
CRIME_DEFINITIONS: dict[str, CrimeDefinition] = {
    "trespassing":    CrimeDefinition("Trespassing",       0.80,   5,  15, 0.003, 3),
    "vandalism":      CrimeDefinition("Vandalism",         0.75,   8,  20, 0.004, 4),
    "shoplifting":    CrimeDefinition("Shoplifting",       0.70,  10,  25, 0.005, 5),
    "pickpocketing":  CrimeDefinition("Pickpocketing",     0.65,  15,  35, 0.007, 6),
    "piracy":         CrimeDefinition("Piracy",            0.60,  20,  45, 0.008, 8),
    "tax_evasion":    CrimeDefinition("Tax Evasion",       0.55,  40,  90, 0.012, 15),
    "identity_theft": CrimeDefinition("Identity Theft",    0.50,  45, 100, 0.014, 18),
    "drug_dealing":   CrimeDefinition("Drug Dealing",      0.50,  50, 110, 0.014, 18),
    "hacking":        CrimeDefinition("Hacking",           0.45,  55, 120, 0.017, 20),
    "gta":            CrimeDefinition("Grand Theft Auto",  0.40,  70, 150, 0.020, 25),
    "assault":        CrimeDefinition("Assault",           0.40,  60, 130, 0.020, 25),
    "arson":          CrimeDefinition("Arson",             0.35,  80, 170, 0.023, 30),
    "bank_robbery":   CrimeDefinition("Bank Robbery",      0.25, 150, 350, 0.027, 45),
    "murder":         CrimeDefinition("Murder",            0.20, 200, 400, 0.030, 50),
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
    # "unknown_crime", "in_debt", "cooldown", "success", "success_no_payout", "failure"
    outcome: str
    crime_label: str = ""
    amount: int = 0  # coins earned (success) or fined (failure); 0 otherwise
    debt: int = 0  # how far below zero the player is now
    cooldown_remaining: int = 0
    flavor: str = ""


def _cooldown_key(user_id: int) -> str:
    return f"economy:cooldown:crime:{user_id}"


async def attempt_crime(redis_client, user_id: int, guild_id: int, crime_key: str) -> CrimeResult:
    definition = CRIME_DEFINITIONS.get(crime_key)
    if definition is None:
        return CrimeResult(outcome="unknown_crime")

    # Otherwise someone already in debt would have nothing left to lose.
    debt = await fines.get_debt(redis_client, user_id)
    if debt:
        return CrimeResult(outcome="in_debt", crime_label=definition.label, debt=debt)

    cooldown_key = _cooldown_key(user_id)
    ttl = await redis_client.ttl(cooldown_key)
    if ttl and ttl > 0:
        return CrimeResult(outcome="cooldown", cooldown_remaining=ttl, crime_label=definition.label)

    # Starts on the attempt itself, win or lose -- same reasoning as
    # /rob: a busted attempt shouldn't be free to instantly retry (with
    # this crime or a different one), or the cooldown wouldn't mean
    # anything.
    await redis_client.set(cooldown_key, "1", ex=await buffs.cooldown_seconds(redis_client, user_id, CRIME_COOLDOWN_SECONDS))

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
        await hot.add(redis_client, user_id, reward)
        return CrimeResult(
            outcome="success", crime_label=definition.label, amount=reward,
            flavor=random.choice(_SUCCESS_FLAVOR),
        )

    fine = await fines.charge(redis_client, user_id, definition.fine_fraction, definition.fine_min)
    return CrimeResult(
        outcome="failure", crime_label=definition.label, amount=fine.amount, debt=fine.debt,
        flavor=random.choice(_FAIL_FLAVOR),
    )
