"""Discord-facing slash commands for the economy game.

This is the ONLY file in the economy/ package that imports discord.py or
knows what an "interaction" is -- everything else (treasury, wallet,
market, ...) is pure game logic that doesn't care whether it's being
called from a slash command, a test script, or anything else. That's
deliberate: it keeps the game logic testable without spinning up a fake
Discord interaction for every test, and keeps this file itself thin
(mostly formatting + wiring, minimal actual logic).
"""
import logging
import random
import time

import discord
from discord import app_commands

from . import atomic, treasury, wallet, bank, hot, payout_log, quotas, taxes, fines, robbery, market, inventory, vault_drops, buffs
from . import crime as crime_module  # aliased: the /crime command's own parameter is also named "crime"

# pets/ depends on economy/ (for the maul-fine wallet/treasury move), not
# the other way around -- economy/robbery.py itself stays completely
# unaware pets/ exists. This one import, right here in the Discord-facing
# command glue (never in robbery.py's own pure logic), is the one place
# allowed to know about both packages. See pets/defense.py's docstring
# for the full reasoning. Wrapped like every other soft dependency in
# this bot (redis itself, moderation's optional packages, ...): if pets/
# is ever missing or broken, /rob just skips the defense check instead of
# taking the whole economy game down with it.
try:
    import idiot.features.pets.defense as pets_defense
except Exception:
    pets_defense = None
from .items import get_item, format_catalog, prestige_badge, CATEGORY_GENERAL, WALLET_SAVER, LUCKY_TRINKET, CROWBAR, PRODUCTIVITY_PILL
from .config import (
    WORK_COOLDOWN_SECONDS,
    BEG_COOLDOWN_SECONDS,
    BEG_MIN_REWARD,
    BEG_MAX_REWARD,
    BEG_SUCCESS_CHANCE,
    LUCKY_TRINKET_DURATION_SECONDS,
    LUCKY_TRINKET_BOOST_FRACTION,
    LUCKY_TRINKET_MAX_BONUS_PER_WIN,
    PRODUCTIVITY_PILL_BOOST_FRACTION,
    PRODUCTIVITY_PILL_MAX_BONUS_PER_USE,
    CROWBAR_ROB_SUCCESS_BONUS,
    CROWBAR_DEFENSE_REDUCTION,
    CROWBAR_WALLETSAVER_BYPASS_CHANCE,
    ITEM_BUYBACK_FRACTION,
    ECONOMY_BANK_DAILY_INTEREST_RATE,
)

log = logging.getLogger("claude-bot")


def _format_seconds(total_seconds: int) -> str:
    minutes, seconds = divmod(max(0, int(total_seconds)), 60)
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def _debt_note(debt: int) -> str:
    """Added to the end of a fine message."""
    if not debt:
        return ""
    return f"\n💸 You're **{debt:,}** coins in debt. No `/crime` or `/rob` until you pay it off."


def _in_debt_message(debt: int) -> str:
    return (
        f"🚫 You're **{debt:,}** coins in debt. Pay it off before you break the law again. "
        f"Anything you earn or get sent goes toward it."
    )


def _cooldown_key(prefix: str, user_id: int) -> str:
    return f"economy:cooldown:{prefix}:{user_id}"


async def _check_cooldown(redis_client, prefix: str, user_id: int, seconds: int) -> int | None:
    """Returns None (and starts the cooldown) if the action is allowed
    right now, or the number of seconds remaining if it isn't. This is a
    TTL-check-then-set, not lock-protected like the money operations --
    the worst case on a race is someone squeezing in a claim a fraction
    of a second early, which has no effect on currency conservation (the
    actual payout is still guarded by treasury.withdraw_from_treasury's
    locked debit), so it isn't worth the extra complexity here."""
    key = _cooldown_key(prefix, user_id)
    ttl = await redis_client.ttl(key)
    if ttl and ttl > 0:
        return ttl
    await redis_client.set(key, "1", ex=await buffs.cooldown_seconds(redis_client, user_id, seconds))
    return None


async def _require_redis(interaction: discord.Interaction):
    """Every command below calls this right after deferring. Returns the
    Redis client, or None after already telling the user the game is
    unavailable -- callers just `return` immediately when they get None
    back."""
    redis_client = await atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send(
            "The economy game isn't set up on this bot right now (Redis isn't installed/configured)."
        )
    return redis_client


# --- /balance ------------------------------------------------------------

@app_commands.command(name="balance", description="Check your (or someone else's) coin balance")
@app_commands.describe(user="Whose balance to check (defaults to you)")
async def balance(interaction: discord.Interaction, user: discord.User | None = None):
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    target = user or interaction.user
    bal = await wallet.get_balance(redis_client, target.id)
    badge = prestige_badge(await inventory.get_inventory(redis_client, target.id))
    await interaction.followup.send(f"💰 {badge}{target.mention} has **{bal:,}** coins.")


# --- /work -----------------------------------------------------------------

@app_commands.command(name="work", description="Work a shift for coins")
async def work(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    await quotas.remember_guild_size(redis_client, interaction.guild.id, interaction.guild.member_count)

    remaining = await _check_cooldown(redis_client, "work", interaction.user.id, WORK_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(
            f"You're still tired from your last shift. Try again in {_format_seconds(remaining)}."
        )
        return

    reward = await treasury.get_current_work_reward(redis_client)
    reward = await buffs.consume_productivity_boost(redis_client, interaction.user.id, reward)
    reward = await buffs.apply_energy_boost(redis_client, interaction.user.id, reward)

    if not await quotas.try_consume_quota(redis_client, interaction.guild.id, reward):
        await interaction.followup.send(
            "This server has hit its daily coin quota from the global treasury. Try again tomorrow (UTC)."
        )
        return

    if not await treasury.withdraw_from_treasury(redis_client, reward):
        await interaction.followup.send(
            "The global treasury is completely dry right now. Hang tight for a vault stimulus drop."
        )
        return

    await wallet.credit_wallet(redis_client, interaction.user.id, reward)
    await payout_log.record(redis_client, reward, time.time())

    await interaction.followup.send(f"💼 You worked a shift and earned **{reward:,}** coins.")


# --- /beg ------------------------------------------------------------------

@app_commands.command(name="beg", description="Beg for spare coins")
async def beg(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    await quotas.remember_guild_size(redis_client, interaction.guild.id, interaction.guild.member_count)

    remaining = await _check_cooldown(redis_client, "beg", interaction.user.id, BEG_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(
            f"Nobody's got spare change for you yet. Try again in {_format_seconds(remaining)}."
        )
        return

    if random.random() > BEG_SUCCESS_CHANCE:
        await interaction.followup.send("You begged and got absolutely nothing. Rough.")
        return

    scalar = await treasury.get_economy_scalar(redis_client)
    low = max(1, int(BEG_MIN_REWARD * scalar))
    high = max(low, int(BEG_MAX_REWARD * scalar))
    reward = random.randint(low, high)
    reward = await buffs.consume_productivity_boost(redis_client, interaction.user.id, reward)
    reward = await buffs.apply_energy_boost(redis_client, interaction.user.id, reward)

    if not await quotas.try_consume_quota(redis_client, interaction.guild.id, reward):
        await interaction.followup.send(
            "This server has hit its daily coin quota from the global treasury. Try again tomorrow (UTC)."
        )
        return

    if not await treasury.withdraw_from_treasury(redis_client, reward):
        await interaction.followup.send(
            "The global treasury is completely dry right now. Hang tight for a vault stimulus drop."
        )
        return

    await wallet.credit_wallet(redis_client, interaction.user.id, reward)

    await interaction.followup.send(f"🥺 Someone took pity on you. You got **{reward:,}** coins.")


# --- /pay ------------------------------------------------------------------

@app_commands.command(name="pay", description="Send coins to another player")
@app_commands.describe(user="Who to pay", amount="How many coins to send")
async def pay(interaction: discord.Interaction, user: discord.User, amount: int):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if amount <= 0:
        await interaction.response.send_message("Amount has to be a positive number.")
        return
    if user.id == interaction.user.id:
        await interaction.response.send_message("You can't pay yourself.")
        return
    if user.bot:
        await interaction.response.send_message("Bots don't have wallets.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    # The sender pays exactly `amount` total; the recipient gets `amount`
    # minus the sender's own current personal tax rate (see taxes.py --
    # driven by the sender's wallet balance, not a per-server figure),
    # and the tax goes to the treasury as a separate debit on top of the
    # net transfer below -- never clawed back out of the recipient after
    # the fact.
    net, tax = await taxes.apply_tax(redis_client, interaction.user.id, amount)

    moved = await wallet.transfer(redis_client, interaction.user.id, user.id, net)
    if not moved:
        await interaction.followup.send("You don't have that many coins.")
        return

    if tax > 0:
        tax_paid = await wallet.debit_wallet(redis_client, interaction.user.id, tax)
        if tax_paid:
            await treasury.deposit_to_treasury(redis_client, tax)
        else:
            # Had enough for the net transfer but not the extra tax on
            # top of it (their balance sat between net and net+tax) --
            # simplest fair resolution is to just waive the tax this one
            # time rather than unwind a transfer that already went
            # through.
            tax = 0

    suffix = f" (a {tax:,}-coin server tax went to the treasury)." if tax > 0 else "."
    await interaction.followup.send(
        f"💸 {interaction.user.mention} paid {user.mention} **{net:,}** coins{suffix}"
    )


# --- /rob ------------------------------------------------------------------

@app_commands.command(name="rob", description="Attempt to rob another player (risky!)")
@app_commands.describe(user="Who to rob")
async def rob(interaction: discord.Interaction, user: discord.User):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if user.id == interaction.user.id or user.bot:
        await interaction.response.send_message("Pick a real target.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    # Checked here, before the pets/ defense roll, so a defended attempt
    # still starts the attacker's cooldown below without attempt_robbery()
    # itself needing to know defense happened first.
    cooldown_remaining = await robbery.peek_cooldown(redis_client, interaction.user.id)
    if cooldown_remaining is not None:
        await interaction.followup.send(
            f"You're laying low after your last attempt. Try again in {_format_seconds(cooldown_remaining)}."
        )
        return

    # Also before the pets/ roll, so a pet can't bury someone deeper.
    debt = await fines.get_debt(redis_client, interaction.user.id)
    if debt:
        await interaction.followup.send(_in_debt_message(debt))
        return

    # Computed once, up front, since a Crowbar now cuts into EVERY layer
    # of a target's defenses instead of doing nothing whenever a target
    # actually had one (see CROWBAR_DEFENSE_REDUCTION and
    # CROWBAR_WALLETSAVER_BYPASS_CHANCE's docstrings in config.py): a flat
    # reduction to pet defense below, a bypass chance against a
    # WalletSaver below that, and its original flat bonus to the final
    # success roll.
    has_crowbar = (await inventory.get_inventory(redis_client, interaction.user.id)).get(CROWBAR, 0) >= 1
    crowbar_bonus = CROWBAR_ROB_SUCCESS_BONUS if has_crowbar else 0.0
    defense_reduction = CROWBAR_DEFENSE_REDUCTION if has_crowbar else 0.0

    if pets_defense is not None:
        defense = await pets_defense.maybe_defend(
            redis_client, interaction.user.id, user.id, defense_chance_reduction=defense_reduction
        )
        if defense.triggered:
            await robbery.start_cooldown(redis_client, interaction.user.id)
            await interaction.followup.send(
                f"🐉 {user.mention}'s {defense.species_label} mauls you the second you get close! "
                f"You're rushed to the hospital and charged a **{defense.fine:,}**-coin medical bill."
                f"{_debt_note(defense.debt)}"
            )
            return

    # Checked after pets/ defense (a mauling should still happen even if
    # the victim also has a WalletSaver equipped -- the dragon doesn't
    # care about your inventory) but before attempt_robbery() actually
    # decides success/failure, same reasoning as the defense check above:
    # a blocked attempt still costs the attacker their cooldown.
    #
    # A Crowbar gets a chance to pry the WalletSaver open instead of just
    # bouncing off it -- it's still consumed either way once this roll
    # happens (prying it open breaks it same as it blocking the hit), but
    # a successful pry lets the attempt fall through to attempt_robbery()
    # below instead of ending the attempt here for free.
    victim_has_wallet_saver = (await inventory.get_inventory(redis_client, user.id)).get(WALLET_SAVER, 0) >= 1
    crowbar_broke_walletsaver = False
    if victim_has_wallet_saver:
        bypassed = has_crowbar and random.random() < CROWBAR_WALLETSAVER_BYPASS_CHANCE
        removed = await inventory.remove_item(redis_client, user.id, WALLET_SAVER, 1)
        if removed and not bypassed:
            await robbery.start_cooldown(redis_client, interaction.user.id)
            await interaction.followup.send(
                f"🛡️ {user.mention}'s WalletSaver absorbs the attempt completely! "
                f"Nothing stolen, no fine -- but it's used up now."
            )
            return
        if removed and bypassed:
            crowbar_broke_walletsaver = True
        # else: it was gone by the time we tried to remove it (rare race,
        # e.g. they just sold it) -- proceed as if there was none.

    result = await robbery.attempt_robbery(redis_client, interaction.user.id, user.id, success_chance_bonus=crowbar_bonus)
    prefix = "🔨 Your Crowbar pries past their WalletSaver! " if crowbar_broke_walletsaver else ""
    if result.outcome == "cooldown":
        await interaction.followup.send(
            f"You're laying low after your last attempt. Try again in {_format_seconds(result.cooldown_remaining)}."
        )
    elif result.outcome == "victim_too_poor":
        await interaction.followup.send(f"{prefix}{user.mention} doesn't have enough coins to be worth robbing.")
    elif result.outcome == "success":
        await interaction.followup.send(f"{prefix}🥷 You robbed {user.mention} for **{result.amount:,}** coins!")
    elif result.outcome == "in_debt":
        await interaction.followup.send(_in_debt_message(result.debt))
    elif result.outcome == "failure":
        await interaction.followup.send(
            f"{prefix}🚨 You got caught robbing {user.mention} and got a **{result.amount:,}**-coin fine."
            f"{_debt_note(result.debt)}"
        )
    else:
        await interaction.followup.send("That didn't work.")


# --- /crime ------------------------------------------------------------

_CRIME_CHOICES = [
    app_commands.Choice(name=definition.label, value=key)
    for key, definition in crime_module.CRIME_DEFINITIONS.items()
]


@app_commands.command(name="crime", description="Attempt a specific crime for coins (risky -- odds and payout vary by crime)")
@app_commands.describe(crime="Which crime to attempt")
@app_commands.choices(crime=_CRIME_CHOICES)
async def crime_cmd(interaction: discord.Interaction, crime: app_commands.Choice[str]):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    await quotas.remember_guild_size(redis_client, interaction.guild.id, interaction.guild.member_count)

    result = await crime_module.attempt_crime(redis_client, interaction.user.id, interaction.guild.id, crime.value)

    if result.outcome == "cooldown":
        await interaction.followup.send(
            f"Still laying low after your last {result.crime_label}. Try again in {_format_seconds(result.cooldown_remaining)}."
        )
    elif result.outcome == "success":
        await interaction.followup.send(
            f"🕵️ **{result.crime_label}** — {result.flavor} You earned **{result.amount:,}** coins."
        )
    elif result.outcome == "success_no_payout":
        await interaction.followup.send(f"🕵️ **{result.crime_label}** — {result.flavor}")
    elif result.outcome == "in_debt":
        await interaction.followup.send(_in_debt_message(result.debt))
    elif result.outcome == "failure":
        await interaction.followup.send(
            f"🚨 **{result.crime_label}** — {result.flavor} You got a **{result.amount:,}**-coin fine."
            f"{_debt_note(result.debt)}"
        )
    else:
        await interaction.followup.send("That didn't work.")


# --- Market: /shop, /sell, /buy, /listings, /inventory, /use ---------------

class ShopGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="shop", description="Browse and buy items straight from the bot")

    @app_commands.command(name="catalog", description="See every general-shop item and its price (pet supplies: /pet shop)")
    async def catalog(self, interaction: discord.Interaction):
        await interaction.response.defer()
        # CATEGORY_GENERAL only -- /pet shop is the dedicated place for
        # pet supplies, on purpose, so this shouldn't duplicate that list.
        # Also an embed rather than plain content: this command used to
        # show EVERY item (general + pet, ~3,500 chars) which blew past
        # Discord's 2000-char plain-message cap and made the command hang
        # on "thinking..." forever (followup.send() raised on the
        # oversized content and nothing was ever sent back to acknowledge
        # the deferred interaction). Scoping to general items alone
        # already gets this comfortably under 2000 chars, but the embed
        # (4,096-char description limit) is kept too as headroom for the
        # general catalog to keep growing on its own.
        embed = discord.Embed(
            title="🛒 Item catalog",
            description=format_catalog(category=CATEGORY_GENERAL),
            color=discord.Color.gold(),
        )
        embed.set_footer(
            text="/shop buy <item_id> buys straight from the bot. /sell lists it for peer resale, "
            "/listings shows what's for sale, /shop sellback sells it straight back to the bot instead. "
            "Looking for pet supplies? See /pet shop."
        )
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="buy", description="Buy an item straight from the bot at its fixed price")
    @app_commands.describe(item_id="Item id (see /shop catalog)", quantity="How many to buy")
    async def buy(self, interaction: discord.Interaction, item_id: str, quantity: app_commands.Range[int, 1, 1000] = 1):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        item = get_item(item_id)
        if item is None:
            await interaction.response.send_message(f"Unknown item `{item_id}`. Check `/shop catalog` for valid ids.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await market.buy_from_shop(redis_client, interaction.user.id, item_id, quantity, interaction.guild.id)
        if result is None:
            await interaction.followup.send(f"You don't have {item.price * quantity:,} coins for {quantity}x {item.name}.")
            return
        await interaction.followup.send(
            f"✅ Bought **{result['qty']}x {item.emoji} {item.name}** for **{result['total_price']:,}** coins."
        )

    @app_commands.command(name="sellback", description="Sell an item straight back to the bot for a fraction of its price")
    @app_commands.describe(item_id="Item id (see /shop catalog)", quantity="How many to sell back")
    async def sellback(self, interaction: discord.Interaction, item_id: str, quantity: app_commands.Range[int, 1, 1000] = 1):
        if interaction.guild is None:
            await interaction.response.send_message("This only works in a server.")
            return
        item = get_item(item_id)
        if item is None:
            await interaction.response.send_message(f"Unknown item `{item_id}`. Check `/shop catalog` for valid ids.")
            return
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return

        result = await market.sell_to_shop(redis_client, interaction.user.id, item_id, quantity, interaction.guild.id)
        if result is None:
            await interaction.followup.send(
                f"You don't have {quantity}x {item.emoji} {item.name} to sell back "
                f"(or the treasury can't cover the payout right now)."
            )
            return
        await interaction.followup.send(
            f"♻️ Sold **{result['qty']}x {item.emoji} {item.name}** back to the bot for **{result['refund']:,}** "
            f"coins ({int(ITEM_BUYBACK_FRACTION * 100)}% of catalog price -- selling to another player with "
            f"`/sell` will usually get you more)."
        )


_shop_group = ShopGroup()


# --- Bank: /bank balance, /bank deposit, /bank withdraw ---------------------

class BankGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="bank", description="Your personal savings account -- safe from /rob, earns daily interest")

    @app_commands.command(name="balance", description="Check your bank balance")
    async def balance(self, interaction: discord.Interaction):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        bal = await bank.get_balance(redis_client, interaction.user.id)
        await interaction.followup.send(
            f"🏦 You have **{bal:,}** coins banked, earning **{ECONOMY_BANK_DAILY_INTEREST_RATE * 100:.2f}%** "
            f"daily interest. Safe from `/rob`, and doesn't count toward your `/pay`/market tax bracket."
        )

    @app_commands.command(name="deposit", description="Move coins from your wallet into your bank")
    @app_commands.describe(amount="How many coins to deposit")
    async def deposit(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1]):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        moved = await bank.deposit(redis_client, interaction.user.id, amount)
        if not moved:
            held = await bank.deposit_refusal(redis_client, interaction.user.id, amount)
            if held:
                await interaction.followup.send(
                    f"The bank won't take crime money. **{held:,}** of your wallet is hot -- "
                    f"spend it or keep it in a house safe. You can deposit up to "
                    f"**{await hot.bankable(redis_client, interaction.user.id):,}**."
                )
                return
            await interaction.followup.send(f"You don't have {amount:,} coins in your wallet.")
            return
        bal = await bank.get_balance(redis_client, interaction.user.id)
        await interaction.followup.send(f"🏦 Deposited **{amount:,}** coins. Bank balance: **{bal:,}**.")

    @app_commands.command(name="withdraw", description="Move coins from your bank back into your wallet")
    @app_commands.describe(amount="How many coins to withdraw")
    async def withdraw(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1]):
        await interaction.response.defer()
        redis_client = await _require_redis(interaction)
        if redis_client is None:
            return
        moved = await bank.withdraw(redis_client, interaction.user.id, amount)
        if not moved:
            await interaction.followup.send(f"You don't have {amount:,} coins in your bank.")
            return
        bal = await bank.get_balance(redis_client, interaction.user.id)
        await interaction.followup.send(f"🏦 Withdrew **{amount:,}** coins. Bank balance: **{bal:,}**.")


_bank_group = BankGroup()


@app_commands.command(name="use", description="Consume an item from your inventory to activate its effect")
@app_commands.describe(item_id="Item id (see /shop catalog)")
async def use_cmd(interaction: discord.Interaction, item_id: str):
    item = get_item(item_id)
    if item is None:
        await interaction.response.send_message(f"Unknown item `{item_id}`. Check `/shop catalog` for valid ids.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    if item_id == LUCKY_TRINKET:
        taken = await inventory.remove_item(redis_client, interaction.user.id, LUCKY_TRINKET, 1)
        if not taken:
            await interaction.followup.send(f"You don't own a {item.emoji} {item.name}.")
            return
        await buffs.activate_lucky_boost(redis_client, interaction.user.id)
        minutes = LUCKY_TRINKET_DURATION_SECONDS // 60
        await interaction.followup.send(
            f"🍀 Lucky Trinket consumed! Every gambling win pays **+{LUCKY_TRINKET_BOOST_FRACTION * 100:.0f}%** "
            f"more (capped at **{LUCKY_TRINKET_MAX_BONUS_PER_WIN:,}** bonus coins per win) for the next "
            f"**{minutes}** minutes."
        )
        return

    if item_id == PRODUCTIVITY_PILL:
        taken = await inventory.remove_item(redis_client, interaction.user.id, PRODUCTIVITY_PILL, 1)
        if not taken:
            await interaction.followup.send(f"You don't own a {item.emoji} {item.name}.")
            return
        await buffs.activate_productivity_boost(redis_client, interaction.user.id)
        await interaction.followup.send(
            f"💊 ProductivityPill consumed! Your NEXT /work, /beg, /crime, or mini-game/activity win pays "
            f"**+{PRODUCTIVITY_PILL_BOOST_FRACTION * 100:.0f}%** more (capped at **{PRODUCTIVITY_PILL_MAX_BONUS_PER_USE:,}** "
            f"bonus coins). Doesn't apply to gambling."
        )
        return

    await interaction.followup.send(f"{item.emoji} {item.name} doesn't do anything when used -- just hang onto it.")


@app_commands.command(name="sell", description="List an item from your inventory on the global market")
@app_commands.describe(item_id="Item id (see /shop)", quantity="How many to list", price="Total price in coins for the whole listing")
async def sell(interaction: discord.Interaction, item_id: str, quantity: int, price: int):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    item = get_item(item_id)
    if item is None:
        await interaction.response.send_message(f"Unknown item `{item_id}`. Check `/shop` for valid ids.")
        return
    if quantity <= 0 or price <= 0:
        await interaction.response.send_message("Quantity and price both need to be positive.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    listing_id = await market.create_listing(redis_client, interaction.user.id, item_id, quantity, price, interaction.guild.id)
    if listing_id is None:
        await interaction.followup.send(f"You don't have {quantity}x of that item to list.")
        return
    await interaction.followup.send(
        f"📌 Listed **{quantity}x {item.emoji} {item.name}** for **{price:,}** coins "
        f"(listing id `{listing_id}`, visible to every server). Anyone anywhere can buy it, "
        f"or you can pull it back with `/cancel {listing_id}`."
    )


@app_commands.command(name="buy", description="Buy a listing from the global market")
@app_commands.describe(listing_id="Listing id (see /listings)")
async def buy(interaction: discord.Interaction, listing_id: str):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return

    result = await market.buy_listing(redis_client, interaction.user.id, listing_id, interaction.guild.id)
    if result is None:
        await interaction.followup.send("That listing is gone, already sold, yours, or you can't afford it.")
        return
    item = get_item(result["item_id"])
    name = item.name if item else result["item_id"]
    emoji = item.emoji if item else ""
    await interaction.followup.send(
        f"✅ Bought **{result['qty']}x {emoji} {name}** for **{result['price']:,}** coins "
        f"from <@{result['seller_id']}> (they received {result['net_to_seller']:,} after a "
        f"{result['tax']:,}-coin server tax)."
    )


@app_commands.command(name="cancel", description="Cancel your own market listing and get the item back")
@app_commands.describe(listing_id="Listing id to cancel")
async def cancel(interaction: discord.Interaction, listing_id: str):
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    cancelled = await market.cancel_listing(redis_client, interaction.user.id, listing_id)
    if not cancelled:
        await interaction.followup.send("That listing doesn't exist or isn't yours.")
        return
    await interaction.followup.send("Listing cancelled, item's back in your inventory.")


@app_commands.command(name="listings", description="See the cheapest active listings for an item")
@app_commands.describe(item_id="Item id (see /shop)")
async def listings(interaction: discord.Interaction, item_id: str):
    item = get_item(item_id)
    if item is None:
        await interaction.response.send_message(f"Unknown item `{item_id}`. Check `/shop` for valid ids.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    active = await market.list_cheapest(redis_client, item_id, limit=10)
    if not active:
        await interaction.followup.send(f"Nobody's currently selling {item.name}.")
        return
    lines = [
        f"`{l['listing_id']}` — {l['qty']}x for **{l['price']:,}** coins (seller <@{l['seller_id']}>)"
        for l in active
    ]
    await interaction.followup.send(f"🏷️ **Cheapest {item.emoji} {item.name} listings**\n" + "\n".join(lines))


@app_commands.command(name="inventory", description="See your (or someone else's) item inventory")
@app_commands.describe(user="Whose inventory to check (defaults to you)")
async def inventory_cmd(interaction: discord.Interaction, user: discord.User | None = None):
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    target = user or interaction.user
    items = await inventory.get_inventory(redis_client, target.id)
    if not items:
        await interaction.followup.send(f"{target.mention} doesn't own any items.")
        return
    lines = []
    for item_id, qty in items.items():
        item = get_item(item_id)
        label = f"{item.emoji} {item.name}" if item else item_id
        lines.append(f"{label} x{qty}")
    await interaction.followup.send(f"🎒 **{target.display_name}'s inventory**\n" + "\n".join(lines))


# --- /richest, /ecostatus ---------------------------------------------------

@app_commands.command(name="richest", description="See the network's richest players")
async def richest(interaction: discord.Interaction):
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    top = await wallet.get_leaderboard(redis_client, limit=10)
    if not top:
        await interaction.followup.send("Nobody's earned any coins yet.")
        return
    lines = []
    for i, (user_id, bal) in enumerate(top):
        badge = prestige_badge(await inventory.get_inventory(redis_client, user_id))
        lines.append(f"{i + 1}. {badge}<@{user_id}> — **{bal:,}** coins")
    await interaction.followup.send("🏆 **Richest players (network-wide)**\n" + "\n".join(lines))


@app_commands.command(name="ecostatus", description="See the current state of the global economy")
async def ecostatus(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    await interaction.response.defer()
    redis_client = await _require_redis(interaction)
    if redis_client is None:
        return
    await quotas.remember_guild_size(redis_client, interaction.guild.id, interaction.guild.member_count)
    treasury_balance = await treasury.get_treasury_balance(redis_client)
    vault_balance = await treasury.get_vault_balance(redis_client)
    scalar, scalar_hour_ago = await treasury.get_scalar_trend(redis_client)
    reward = await treasury.get_current_work_reward(redis_client)
    tax_rate = await taxes.compute_tax_rate(redis_client, interaction.user.id)
    quota_left = await quotas.get_quota_remaining(redis_client, interaction.guild.id)

    if scalar_hour_ago is None:
        scalar_line = f"Current economy scalar: **{scalar:.4f}**"
    else:
        if scalar > scalar_hour_ago:
            arrow = "\N{UPWARDS BLACK ARROW}"
        elif scalar < scalar_hour_ago:
            arrow = "\N{DOWNWARDS BLACK ARROW}"
        else:
            arrow = "\N{RIGHTWARDS BLACK ARROW}"
        scalar_line = (
            f"Current economy scalar: **{scalar:.4f}** "
            f"({arrow} from {scalar_hour_ago:.4f} an hour ago)"
        )

    await interaction.followup.send(
        "📊 **Economy status**\n"
        f"Global treasury: **{treasury_balance:,}** coins\n"
        f"Frozen vault: **{vault_balance:,}** coins\n"
        f"{scalar_line}\n"
        f"Current /work reward: **{reward:,}** coins\n"
        f"Your personal tax rate: **{tax_rate * 100:.1f}%**\n"
        f"This server's remaining daily quota: **{quota_left:,}** coins"
    )


# --- Wiring ------------------------------------------------------------

_ALL_COMMANDS = [
    balance, work, beg, pay, rob, crime_cmd,
    sell, buy, cancel, listings, inventory_cmd, use_cmd,
    richest, ecostatus,
]


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- adds every economy command above onto the tree
    so the existing per-guild sync picks them up automatically,
    with no other changes needed there."""
    for command in _ALL_COMMANDS:
        tree.add_command(command)
    tree.add_command(_shop_group)
    tree.add_command(_bank_group)


async def start_background_tasks(client: discord.Client, logger: logging.Logger) -> None:
    """Call once from on_ready (wrapped in asyncio.create_task, with the
    task held onto in main.py). Seeds the treasury/vault on first ever
    run, then loops forever watching for vault-drop conditions. Safe to
    call even if `redis` isn't installed -- logs a warning and returns,
    the commands themselves independently check for Redis and report
    "unavailable" rather than crashing."""
    global log
    log = logger
    await vault_drops.start(client, logger)
