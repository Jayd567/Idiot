"""Every tunable number for the economy game in one place, all
overridable with an env var so retuning the game never needs a code
change. Nothing here touches Redis or Discord -- pure constants.
"""
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# --- The Core Rules -----------------------------------------------------

# Exactly this many coins exist, ever. Nothing anywhere in this package
# creates or destroys a coin outside of this file's two numbers below --
# every credit somewhere is a debit somewhere else. See treasury.py's
# module docstring for the exact invariant this is meant to guarantee.
TOTAL_SUPPLY = _int_env("ECONOMY_TOTAL_SUPPLY", 280_000_000)

# Day-one split: this much starts in the treasury for players to earn...
INITIAL_CIRCULATION = _int_env("ECONOMY_INITIAL_CIRCULATION", 14_000_000)
# ...and the rest starts locked in the frozen Stabilization Vault. Always
# derived from the two numbers above rather than hardcoded separately, so
# they can never drift out of sync with TOTAL_SUPPLY.
INITIAL_VAULT = TOTAL_SUPPLY - INITIAL_CIRCULATION

if INITIAL_CIRCULATION < 0 or INITIAL_CIRCULATION > TOTAL_SUPPLY:
    raise ValueError(
        f"ECONOMY_INITIAL_CIRCULATION ({INITIAL_CIRCULATION}) must be between "
        f"0 and ECONOMY_TOTAL_SUPPLY ({TOTAL_SUPPLY})"
    )


# --- Faucets --------------------------------------------------------------

# /work: reliable, on-cooldown, no randomness in whether it pays out.
WORK_BASE_REWARD = _int_env("ECONOMY_WORK_BASE_REWARD", 100)
WORK_COOLDOWN_SECONDS = _int_env("ECONOMY_WORK_COOLDOWN_SECONDS", 30 * 60)

# /beg: smaller, faster cooldown, and can just fail outright.
BEG_MIN_REWARD = _int_env("ECONOMY_BEG_MIN_REWARD", 1)
BEG_MAX_REWARD = _int_env("ECONOMY_BEG_MAX_REWARD", 20)
BEG_SUCCESS_CHANCE = _float_env("ECONOMY_BEG_SUCCESS_CHANCE", 0.6)
BEG_COOLDOWN_SECONDS = _int_env("ECONOMY_BEG_COOLDOWN_SECONDS", 5 * 60)

# Dynamic system scalar: every faucet payout (/work, /beg, /crime, every
# mini-game/activity win) gets multiplied by Global Treasury balance /
# Total Active Circulation (see treasury.py's get_economy_scalar()) --
# replaces the old fixed per-guild claims-halving curve with one number
# that reacts to the whole network's actual state instead of decaying on
# a fixed schedule. Floored here so a drained treasury can never scale a
# payout all the way to zero.
ECONOMY_SCALAR_FLOOR = _float_env("ECONOMY_SCALAR_FLOOR", 0.01)
# ...and capped, because treasury / circulation explodes while almost
# nothing is in circulation (e.g. a fresh network: 14M treasury / 104
# circulating coins = a 134,000x scalar, a 13M-coin /work that no daily
# quota can ever cover -- so nothing pays out, circulation never grows,
# and the economy deadlocks).
ECONOMY_SCALAR_CEILING = _float_env("ECONOMY_SCALAR_CEILING", 2.0)


# --- Sinks: robbery ---------------------------------------------------

ROB_SUCCESS_CHANCE = _float_env("ECONOMY_ROB_SUCCESS_CHANCE", 0.35)
# On a successful rob, steal a random fraction of the victim's balance,
# up to this much.
ROB_MAX_STEAL_FRACTION = _float_env("ECONOMY_ROB_MAX_STEAL_FRACTION", 0.25)
# On a failed rob, pay a fine (to the treasury, not the victim) equal to
# this fraction of everything the robber owns, or the minimum if that's
# bigger. See fines.py.
ROB_FAILURE_FINE_FRACTION = _float_env("ECONOMY_ROB_FAILURE_FINE_FRACTION", 0.02)
ROB_FAILURE_FINE_MIN = _int_env("ECONOMY_ROB_FAILURE_FINE_MIN", 50)
ROB_COOLDOWN_SECONDS = _int_env("ECONOMY_ROB_COOLDOWN_SECONDS", 15 * 60)
# Not worth robbing someone with less than this -- avoids "successfully"
# stealing 1 coin from someone with 3.
ROB_MIN_VICTIM_BALANCE = _int_env("ECONOMY_ROB_MIN_VICTIM_BALANCE", 50)


# --- Faucet/sink: /crime -------------------------------------------------

# One shared cooldown across every crime type (see crime.py) -- you can't
# dodge it by picking a different crime than last time. Sits between
# /beg's (fast, small) and /rob's/'work's (slower, bigger) since crime is
# meant to be a bigger swing than begging but not exclusive like robbing
# someone.
CRIME_COOLDOWN_SECONDS = _int_env("ECONOMY_CRIME_COOLDOWN_SECONDS", 12 * 60)


# --- Network controls ---------------------------------------------------

# Regional quota: the most a single Discord server's members can
# collectively drain from GLOBAL_TREASURY via faucets in one UTC day.
# Scales with server size instead of being one flat number for every
# server regardless of population: cap = QUOTA_BASE + member_count *
# QUOTA_PER_MEMBER, capped at QUOTA_MAX. quotas.py has no Discord client
# of its own to ask how big a server is, so economy/commands.py
# opportunistically reports it (remember_guild_size()) whenever a command
# already has `interaction.guild` in hand; DEFAULT_MEMBERS is the
# assumption used for a server quotas.py hasn't heard about yet.
REGIONAL_DAILY_QUOTA = _int_env("ECONOMY_REGIONAL_DAILY_QUOTA", 50_000)
REGIONAL_DAILY_QUOTA_PER_MEMBER = _int_env("ECONOMY_REGIONAL_DAILY_QUOTA_PER_MEMBER", 500)
REGIONAL_DAILY_QUOTA_MAX = _int_env("ECONOMY_REGIONAL_DAILY_QUOTA_MAX", 400_000)
REGIONAL_DAILY_QUOTA_DEFAULT_MEMBERS = _int_env("ECONOMY_REGIONAL_DAILY_QUOTA_DEFAULT_MEMBERS", 20)

# Personal progressive tax: the rate on any transaction is a function of
# the TRANSACTING player's own current wallet balance, not a per-server
# wealth approximation -- three flat brackets. See taxes.py.
TAX_BRACKET_LOW = _int_env("ECONOMY_TAX_BRACKET_LOW", 5_000)
TAX_BRACKET_HIGH = _int_env("ECONOMY_TAX_BRACKET_HIGH", 50_000)
TAX_RATE_LOW = _float_env("ECONOMY_TAX_RATE_LOW", 0.02)
TAX_RATE_MID = _float_env("ECONOMY_TAX_RATE_MID", 0.08)
TAX_RATE_HIGH = _float_env("ECONOMY_TAX_RATE_HIGH", 0.25)

# Algorithmic vault drops: if the treasury balance falls at or below this
# threshold, the background loop releases a stimulus from the frozen
# vault back into the treasury.
VAULT_DROP_THRESHOLD = _int_env("ECONOMY_VAULT_DROP_THRESHOLD", 50_000)
VAULT_DROP_FRACTION = _float_env("ECONOMY_VAULT_DROP_FRACTION", 0.01)
VAULT_DROP_CHECK_INTERVAL_SECONDS = _int_env("ECONOMY_VAULT_DROP_CHECK_INTERVAL_SECONDS", 10 * 60)


# --- Item buffs: Lucky Trinket (see items.py, buffs.py) -------------------

# How long a used Lucky Trinket's gambling boost lasts, and how much
# extra it adds to every gambling win's gross payout while active (see
# gambling/wagering.py's pay_winnings()). The bonus is a % of the win, but
# capped at a flat coin amount per single win (MAX_BONUS_PER_WIN) -- a
# percentage boost on gambling winnings otherwise scales with how much
# someone can afford to wager, which means a whale placing a huge bet
# during the boost window extracts a far bigger absolute payoff from the
# same flat item price than someone betting small. The cap keeps the item
# fully useful for an ordinary-sized bet while stopping it from being a
# pure force-multiplier on a wallet that's already huge.
LUCKY_TRINKET_DURATION_SECONDS = _int_env("ECONOMY_LUCKY_TRINKET_DURATION_SECONDS", 30 * 60)
LUCKY_TRINKET_BOOST_FRACTION = _float_env("ECONOMY_LUCKY_TRINKET_BOOST_FRACTION", 0.15)
LUCKY_TRINKET_MAX_BONUS_PER_WIN = _int_env("ECONOMY_LUCKY_TRINKET_MAX_BONUS_PER_WIN", 500)

# A used ProductivityPill arms this flag for up to this long, waiting for
# the next faucet payout to actually consume it -- generous, so it never
# expires unused just because someone forgot to /work right after buying
# it, but not infinite either.
PRODUCTIVITY_PILL_ARMED_SECONDS = _int_env("ECONOMY_PRODUCTIVITY_PILL_ARMED_SECONDS", 24 * 60 * 60)
PRODUCTIVITY_PILL_BOOST_FRACTION = _float_env("ECONOMY_PRODUCTIVITY_PILL_BOOST_FRACTION", 0.10)
# Same reasoning as LUCKY_TRINKET_MAX_BONUS_PER_WIN above: most faucet
# payouts this applies to (/work, /beg, /crime, most mini-games) are
# small and structural, but activities/farming.py's cash-out sums a
# reward across a whole grid of plots into ONE payout, which can land in
# the high hundreds to low thousands on a good run -- an uncapped % of
# that is exactly the same "flat item price, payout scales with the
# outcome" problem the Lucky Trinket cap exists to prevent, so this gets
# the same kind of ceiling.
PRODUCTIVITY_PILL_MAX_BONUS_PER_USE = _int_env("ECONOMY_PRODUCTIVITY_PILL_MAX_BONUS_PER_USE", 300)


# --- Item: Crowbar (see items.py, robbery.py, pets/defense.py) ------------

# Flat addition to ROB_SUCCESS_CHANCE for whoever owns a Crowbar, capped
# below 1.0 so a robbery can never become a guaranteed sure thing.
CROWBAR_ROB_SUCCESS_BONUS = _float_env("ECONOMY_CROWBAR_ROB_SUCCESS_BONUS", 0.15)
ROB_SUCCESS_CHANCE_CAP = _float_env("ECONOMY_ROB_SUCCESS_CHANCE_CAP", 0.90)
# A Crowbar also chips away at BOTH of a target's other defenses, instead
# of doing nothing against them: a flat reduction to a defended pet's
# passive maul chance, and a chance to pry open a WalletSaver instead of
# just bouncing off it outright (the WalletSaver is still consumed either
# way once this roll happens -- prying it open breaks it, same as it
# blocking the hit).
CROWBAR_DEFENSE_REDUCTION = _float_env("ECONOMY_CROWBAR_DEFENSE_REDUCTION", 0.15)
CROWBAR_WALLETSAVER_BYPASS_CHANCE = _float_env("ECONOMY_CROWBAR_WALLETSAVER_BYPASS_CHANCE", 0.35)


# --- Item: Offshore Account (see items.py, taxes.py) -----------------------

# Multiplicative cut off the dynamic tax rate for whoever owns one --
# 0.5 means they pay half the tax rate everyone else in that server pays,
# not that their tax is waived entirely.
OFFSHORE_ACCOUNT_TAX_REDUCTION_FRACTION = _float_env("ECONOMY_OFFSHORE_ACCOUNT_TAX_REDUCTION_FRACTION", 0.5)


# --- Personal bank/savings (see bank.py) ------------------------------------

# Daily interest rate credited to whatever's sitting in a player's bank
# -- accrued lazily (no background loop; computed off elapsed time
# whenever the account is touched), and paid out of GLOBAL_TREASURY like
# any other faucet, capped to whatever the treasury can actually cover
# right now rather than minting coins from nothing.
ECONOMY_BANK_DAILY_INTEREST_RATE = _float_env("ECONOMY_BANK_DAILY_INTEREST_RATE", 0.005)


# --- Item liquidation: /shop sellback ---------------------------------------

# Selling any item straight back to the bot (rather than waiting on a
# peer buyer via /sell) refunds this fraction of its catalog price --
# a guaranteed floor so an unwanted item is never stuck in an inventory
# forever, deliberately worse than the resale market should ever be so
# it's always the fallback, not the first move.
ITEM_BUYBACK_FRACTION = _float_env("ECONOMY_ITEM_BUYBACK_FRACTION", 0.5)


REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379")
