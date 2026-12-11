"""The passive rob-defense check. Called from economy/commands.py's
`/rob` -- NOT from economy/robbery.py itself, and not by accident: economy/
is meant to stay unaware of every other package that depends on it
(games/, gambling/, crypto/ all import economy/, never the other way
around). pets/ is allowed to depend on economy/ (for the wallet/treasury
fine below) the same way those other packages do, but the reverse edge
(economy/ importing pets/) would only be safe as glue code in the
Discord-facing command layer, not inside economy's own pure logic --
so that's exactly where this gets wired in.
"""
import random
import time
from dataclasses import dataclass

from idiot.features.economy import wallet as economy_wallet
from idiot.features.economy import treasury as economy_treasury

from . import care
from .config import DEFENSE_CARE_THRESHOLD, MAUL_FINE_MIN_FRACTION, MAUL_FINE_MAX_FRACTION


@dataclass
class DefenseResult:
    triggered: bool
    species_label: str = ""
    fine: int = 0


async def maybe_defend(redis_client, attacker_id: int, victim_id: int, defense_chance_reduction: float = 0.0) -> DefenseResult:
    """Checks whether the intended ROBBERY VICTIM has a living,
    well-cared-for, defense-capable pet, and if so rolls its passive
    chance to maul the attacker. Returns a no-op DefenseResult(triggered=
    False) in every case where nothing should happen -- no pet, a
    species that can't defend (defense_chance == 0, e.g. Rock/Dog/Cat),
    a neglected pet (below DEFENSE_CARE_THRESHOLD average care), or a
    failed roll.

    `defense_chance_reduction` is a flat subtraction off the species'
    listed defense_chance before rolling -- economy/commands.py passes
    CROWBAR_DEFENSE_REDUCTION here when the attacker owns a Crowbar, so
    that item does something against a defended pet instead of only ever
    affecting the final success-chance roll. Passive pet defense and
    WalletSaver used to be the two robbery counters a Crowbar had no
    answer for at all; this is one half of fixing that (see
    economy/commands.py's `/rob` for the WalletSaver-bypass half).

    On a trigger, fines the ATTACKER a random fraction of their OWN
    wallet balance straight to the treasury (see config.py's docstring
    on why the fine doesn't go to the victim) and returns how much, so
    the caller can tell both users what happened.
    """
    record, _departure_message = await care.get_pet(redis_client, victim_id)
    if record is None:
        return DefenseResult(triggered=False)

    species = record.species
    effective_chance = max(0.0, species.defense_chance - max(0.0, defense_chance_reduction))
    if effective_chance <= 0:
        return DefenseResult(triggered=False)

    stats = care.compute_stats(record, time.time())
    average_care = sum(stats.values()) / len(stats)
    if average_care < DEFENSE_CARE_THRESHOLD:
        return DefenseResult(triggered=False)

    if random.random() >= effective_chance:
        return DefenseResult(triggered=False)

    attacker_balance = await economy_wallet.get_balance(redis_client, attacker_id)
    fine_fraction = random.uniform(MAUL_FINE_MIN_FRACTION, MAUL_FINE_MAX_FRACTION)
    fine = min(attacker_balance, max(0, int(attacker_balance * fine_fraction)))
    if fine > 0:
        debited = await economy_wallet.debit_wallet(redis_client, attacker_id, fine)
        if debited:
            await economy_treasury.deposit_to_treasury(redis_client, fine)
        else:
            fine = 0

    return DefenseResult(triggered=True, species_label=species.name, fine=fine)
