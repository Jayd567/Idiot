"""/house: buy a home, keep coins in its safe, store items, show off
trophies, pay property tax, and rob other people's safes."""
import random
import time

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import fines, inventory, robbery
from idiot.features.economy.commands import _debt_note, _format_seconds, _in_debt_message
from idiot.features.economy.config import CROWBAR_DEFENSE_REDUCTION
from idiot.features.economy.items import CROWBAR
from idiot.features.fishing import store as fishing_store
from idiot.features.fishing import trophies

from idiot import client

from . import maid as maid_module
from . import market, mine as mine_module, rules, sleep, store
from .config import CHORES, FLOORS, LOCATIONS, ROB_MIN_SAFE, SAFE_PRICE, UPGRADES, SECURITY_LABELS, SIZE_LABELS, SIZES, WALLS
from .store import Refused
from .views import (ConfirmView, house_embed, house_title, item_name, maid_embed, market_embed, mine_embed,
                    tank_embed)

try:
    import idiot.features.pets.defense as pets_defense
except Exception:
    pets_defense = None

_LOCATIONS = [app_commands.Choice(name=f"{label} (from {price:,})", value=key)
              for key, (label, price) in LOCATIONS.items()]
_SIZES = [app_commands.Choice(name=f"{SIZE_LABELS[key]} (x{mult:g} price)", value=key) for key, mult in SIZES.items()]
_FLOORS = [app_commands.Choice(name=f"{label} ({'free' if not price else f'from {price:,}'})", value=key)
           for key, (label, price) in FLOORS.items()]
_WALLS = [app_commands.Choice(name=f"{label} ({'free' if not price else f'from {price:,}'})", value=key)
          for key, (label, price) in WALLS.items()]
_SAFE_SIZES = [app_commands.Choice(name=SIZE_LABELS[key], value=key) for key in SIZES]
_SECURITY = [app_commands.Choice(name=label, value=key) for key, label in SECURITY_LABELS.items()]
_CHORES = [app_commands.Choice(name=label, value=key) for key, label in CHORES.items()]
_MINE_ACTIONS = [app_commands.Choice(name="Dig a meter deeper", value="dig"),
                 app_commands.Choice(name="See what you've found", value="finds"),
                 app_commands.Choice(name="Fill the hole (2,000 a meter)", value="fill")]
_UPGRADES = [app_commands.Choice(name=f"{label} ({price:,})", value=key) for key, (label, price) in UPGRADES.items()]


async def _open(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return None
    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Houses aren't set up on this bot right now (Redis isn't installed/configured).")
    return redis_client


async def _inventory_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    held = await inventory.get_inventory(redis_client, interaction.user.id)
    return _item_choices({k: v for k, v in held.items() if v > 0}, current)


async def _storage_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    house = await store.get(redis_client, interaction.user.id, time.time())
    return _item_choices(house.storage if house else {}, current)


def _item_choices(items: dict, current: str) -> list[app_commands.Choice[str]]:
    needle = current.casefold().strip()
    return [app_commands.Choice(name=f"{item_name(item_id)} (x{qty:,})", value=item_id)
            for item_id, qty in sorted(items.items()) if needle in item_name(item_id).casefold()][:25]


async def _earned_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    earned = await fishing_store.earned_ids(redis_client, interaction.user.id)
    return _trophy_choices((t for t in trophies.TROPHIES if t.id in earned), current)


async def _shelf_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    house = await store.get(redis_client, interaction.user.id, time.time())
    shelf = house.shelf if house else []
    return _trophy_choices((trophies.BY_ID[t] for t in shelf if t in trophies.BY_ID), current)


async def _tank_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    from idiot.features.fishing import data as fish_data

    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        return []
    house = await store.get(redis_client, interaction.user.id, time.time())
    needle = current.casefold().strip()
    choices = []
    for catch in house.tank if house else []:
        fish = fish_data.FISH.get(catch["fish"])
        name = f"{fish.name if fish else catch['fish']} ({catch['kg']:g} kg)"
        if needle in name.casefold():
            choices.append(app_commands.Choice(name=name, value=catch["id"]))
    return choices[:25]


def _trophy_choices(pool, current: str) -> list[app_commands.Choice[str]]:
    needle = current.casefold().strip()
    return [app_commands.Choice(name=f"{t.name} ({t.tier.title()})", value=t.id)
            for t in pool if needle in t.name.casefold()][:25]


class HouseGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="house", description="Buy a house, keep coins and items in it, show off trophies")

    @app_commands.command(name="buy", description="Buy a house, or move to a new one (your stuff comes with you)")
    @app_commands.describe(location="Where to live", size="How big", floor="Floor material", walls="Wall material")
    @app_commands.choices(location=_LOCATIONS, size=_SIZES, floor=_FLOORS, walls=_WALLS)
    async def buy(self, interaction: discord.Interaction, location: app_commands.Choice[str],
                  size: app_commands.Choice[str], floor: app_commands.Choice[str], walls: app_commands.Choice[str]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        user_id = interaction.user.id
        choice = (location.value, size.value, floor.value, walls.value)
        try:
            cost, refund = await store.quote(redis_client, user_id, *choice, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return

        what = (f"a {SIZE_LABELS[size.value]} House in {LOCATIONS[location.value][0]} "
                f"({FLOORS[floor.value][0].lower()} floors, {WALLS[walls.value][0].lower()} walls)")
        text = f"Buy {what} for **{cost:,}** coins?"
        if refund:
            net = cost - refund
            settle = f"you pay **{net:,}**" if net >= 0 else f"you get **{-net:,}** back"
            text += (f"\nYour current house sells for {refund:,}, so {settle}. "
                     f"Your safe, storage and trophy shelf move with you.")
        house_price = await market.price(redis_client, location.value, size.value, time.time())
        text += f"\nProperty tax: {rules.daily_tax(house_price):,} a day."

        async def confirmed() -> str:
            house = await store.buy(redis_client, user_id, *choice, time.time())
            return f"Welcome home. {house_title(house)} is yours."

        view = ConfirmView(user_id, "Buy", confirmed)
        view.message = await interaction.followup.send(text, view=view)

    @app_commands.command(name="stats", description="See a house: value, tax, safe, storage and trophies")
    @app_commands.describe(user="Whose house (default: yours)")
    async def stats(self, interaction: discord.Interaction, user: discord.User | None = None):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        who = user or interaction.user
        house = await store.get(redis_client, who.id, time.time())
        if house is None:
            mine = who.id == interaction.user.id
            await interaction.followup.send("You don't own a house yet. Buy one with /house buy." if mine
                                            else f"{who.display_name} doesn't own a house.")
            return
        appraisal = await store.appraise(redis_client, house, time.time())
        await interaction.followup.send(embed=house_embed(who.display_name, house, own=who.id == interaction.user.id,
                                                          appraisal=appraisal))

    @app_commands.command(name="market", description="Today's house prices in every area")
    async def market(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        await interaction.followup.send(embed=market_embed(await market.board(redis_client, time.time())))

    @app_commands.command(name="renovate", description="New floors or walls (changes your rating; old ones aren't refunded)")
    @app_commands.describe(floor="New floor", walls="New walls")
    @app_commands.choices(floor=_FLOORS, walls=_WALLS)
    async def renovate(self, interaction: discord.Interaction, floor: app_commands.Choice[str] | None = None,
                       walls: app_commands.Choice[str] | None = None):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        now = time.time()
        try:
            house, cost = await store.renovate(redis_client, interaction.user.id, floor.value if floor else None,
                                               walls.value if walls else None, now)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        score = (await store.appraise(redis_client, house, now))[0]
        paid = f" for **{cost:,}** coins" if cost else ""
        await interaction.followup.send(
            f"🔨 Renovated{paid}: {FLOORS[house.floor][0].lower()} floors, {WALLS[house.walls][0].lower()} walls. "
            f"Your rating is now {score}.")

    @app_commands.command(name="upgrade", description="Add an aquarium or a kitchen to your house")
    @app_commands.describe(upgrade="What to add")
    @app_commands.choices(upgrade=_UPGRADES)
    async def upgrade(self, interaction: discord.Interaction, upgrade: app_commands.Choice[str]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.buy_upgrade(redis_client, interaction.user.id, upgrade.value, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        label, price = UPGRADES[upgrade.value]
        how = {
            "aquarium": "Catches now get an **Add to aquarium** button (5 fish max).",
            "greenhouse": "/farm comes round every 20 minutes and pays 40% more.",
            "toolshed": "/dig pays 50% more and turns up less dirt.",
            "mine": "Dig under the house with `/house mine`.",
            "workbench": "If your factory breaks down mid-shift, it gets fixed straight away for 25% less.",
            "maid": "Give her up to three chores with `/house maid`.",
        }.get(upgrade.value, "When a hunt brings back something that fits, you can cook it for shorter cooldowns.")
        await interaction.followup.send(f"🔨 Built a **{label}** for **{price:,}** coins. {how}")

    @app_commands.command(name="aquarium", description="See your aquarium, or put a fish back in your keepnet")
    @app_commands.describe(remove="A fish to take out (it goes back to your keepnet)")
    @app_commands.autocomplete(remove=_tank_autocomplete)
    async def aquarium(self, interaction: discord.Interaction, remove: str | None = None):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        now = time.time()
        if remove:
            try:
                await store.tank_remove(redis_client, interaction.user.id, remove, now)
            except Refused as refused:
                await interaction.followup.send(str(refused))
                return
            await interaction.followup.send("Moved it back to your keepnet.")
            return
        house = await store.get(redis_client, interaction.user.id, now)
        if house is None or not house.aquarium:
            await interaction.followup.send("You don't have an aquarium. Build one with /house upgrade.")
            return
        await interaction.followup.send(embed=tank_embed(interaction.user.display_name, house))

    @app_commands.command(name="sleep", description="Sleep for 10 minutes, then be Rested for an hour")
    async def sleep_(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await sleep.start(redis_client, interaction.user.id, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(
            "💤 Lights out for 10 minutes. Only /house commands work while you sleep. Sleep the whole way through "
            "and you'll be Rested for an hour: /hunt, /dig and /farm pay 25% more.")

    @app_commands.command(name="wake", description="Get up early (you won't be Rested)")
    async def wake(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await sleep.wake(redis_client, interaction.user.id)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send("You're up. No Rested bonus this time.")

    @app_commands.command(name="mine", description="Dig under your house for old and valuable finds")
    @app_commands.describe(action="What to do")
    @app_commands.choices(action=_MINE_ACTIONS)
    async def mine(self, interaction: discord.Interaction, action: app_commands.Choice[str]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        user_id, now = interaction.user.id, time.time()
        try:
            if action.value == "dig":
                result = await mine_module.dig(redis_client, user_id, interaction.guild.id, now, random.Random())
                found = (f"**{result.find.label}** worth **{result.coins:,}** coins" if result.coins
                         else f"**{result.find.label}**" + (" (couldn't be paid out right now)" if result.find.high else ""))
                await interaction.followup.send(f"⛏️ {result.depth} m down: {result.find.emoji} {found}.")
            elif action.value == "fill":
                meters, cost = await mine_module.fill(redis_client, user_id, now)
                await interaction.followup.send(f"Filled in {meters} m of hole for **{cost:,}** coins.")
            else:
                house = await store.get(redis_client, user_id, now)
                if house is None:
                    raise Refused("You don't own a house.")
                await interaction.followup.send(embed=mine_embed(interaction.user.display_name, house,
                                                                 await mine_module.finds(redis_client, user_id)))
        except Refused as refused:
            await interaction.followup.send(str(refused))

    @app_commands.command(name="maid", description="Check on your Robot Maid, or give her chores")
    @app_commands.describe(chore1="First chore", chore2="Second chore", chore3="Third chore")
    @app_commands.choices(chore1=_CHORES, chore2=_CHORES, chore3=_CHORES)
    async def maid(self, interaction: discord.Interaction, chore1: app_commands.Choice[str] | None = None,
                   chore2: app_commands.Choice[str] | None = None, chore3: app_commands.Choice[str] | None = None):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        now = time.time()
        chores = [c.value for c in (chore1, chore2, chore3) if c is not None]
        if chores:
            try:
                await maid_module.set_chores(redis_client, interaction.user.id, chores, now)
            except Refused as refused:
                await interaction.followup.send(str(refused))
                return
            await interaction.followup.send("🤖 Her chores: " + ", ".join(CHORES[c] for c in chores) + ".")
            return
        house = await store.get(redis_client, interaction.user.id, now)
        if house is None or "maid" not in house.upgrades:
            await interaction.followup.send("You don't have a Robot Maid. She's 250,000 coins from /house upgrade.")
            return
        await interaction.followup.send(embed=maid_embed(house, now))

    @app_commands.command(name="deposit", description="Put coins from your wallet in your house safe")
    @app_commands.describe(amount="How many coins")
    async def deposit(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            house = await store.deposit(redis_client, interaction.user.id, amount, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(
            f"🔐 Put **{amount:,}** coins in your safe. It holds {house.safe_coins:,} / {house.safe_capacity:,}.")

    @app_commands.command(name="withdraw", description="Take coins out of your house safe")
    @app_commands.describe(amount="How many coins")
    async def withdraw(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            house = await store.withdraw(redis_client, interaction.user.id, amount, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(f"Took **{amount:,}** coins out of your safe. {house.safe_coins:,} left in it.")

    @app_commands.command(name="safe", description="Buy a new safe (replaces the old one, coins stay inside)")
    @app_commands.describe(size="Safe size (can't be bigger than your house)", security="Harder to rob, costs more")
    @app_commands.choices(size=_SAFE_SIZES, security=_SECURITY)
    async def safe(self, interaction: discord.Interaction, size: app_commands.Choice[str],
                   security: app_commands.Choice[str]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            house = await store.set_safe(redis_client, interaction.user.id, size.value, security.value, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        price = SAFE_PRICE[(size.value, security.value)]
        await interaction.followup.send(
            f"🔐 Installed a {size.name.lower()} safe with {security.name.lower()} security"
            f"{f' for **{price:,}** coins' if price else ''}. It holds up to {house.safe_capacity:,}.")

    @app_commands.command(name="store", description="Keep an item in your house")
    @app_commands.describe(item="An item from your inventory", amount="How many")
    @app_commands.autocomplete(item=_inventory_autocomplete)
    async def store_(self, interaction: discord.Interaction, item: str, amount: app_commands.Range[int, 1] = 1):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.store_item(redis_client, interaction.user.id, item, amount, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(f"📦 Stored {amount:,}x **{item_name(item)}** in your house.")

    @app_commands.command(name="take", description="Take an item out of your house")
    @app_commands.describe(item="A stored item", amount="How many")
    @app_commands.autocomplete(item=_storage_autocomplete)
    async def take(self, interaction: discord.Interaction, item: str, amount: app_commands.Range[int, 1] = 1):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.take_item(redis_client, interaction.user.id, item, amount, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(f"Took {amount:,}x **{item_name(item)}** back to your inventory.")

    @app_commands.command(name="shelf", description="Put a fishing trophy on your shelf (up to 10)")
    @app_commands.describe(trophy="One of your trophies")
    @app_commands.autocomplete(trophy=_earned_autocomplete)
    async def shelf(self, interaction: discord.Interaction, trophy: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            house = await store.shelve(redis_client, interaction.user.id, trophy, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(f"🏆 **{trophies.BY_ID[trophy].name}** is on your shelf ({len(house.shelf)}/10).")

    @app_commands.command(name="unshelf", description="Take a trophy off your shelf")
    @app_commands.describe(trophy="A trophy on your shelf")
    @app_commands.autocomplete(trophy=_shelf_autocomplete)
    async def unshelf(self, interaction: discord.Interaction, trophy: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.unshelve(redis_client, interaction.user.id, trophy, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        name = trophies.BY_ID[trophy].name if trophy in trophies.BY_ID else "That trophy"
        await interaction.followup.send(f"Took **{name}** off your shelf.")

    @app_commands.command(name="paytax", description="Pay off unpaid property tax")
    async def paytax(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            paid = await store.pay_tax(redis_client, interaction.user.id, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        house = await store.get(redis_client, interaction.user.id, time.time())
        left = f" You still owe {house.debt:,}." if house and house.debt else " Your house is unlocked."
        await interaction.followup.send(f"Paid **{paid:,}** in property tax.{left}")

    @app_commands.command(name="sell", description="Sell your house (safe coins and stored items come back to you)")
    async def sell(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        user_id = interaction.user.id
        house = await store.get(redis_client, user_id, time.time())
        if house is None:
            await interaction.followup.send("You don't own a house.")
            return
        value = (await store.appraise(redis_client, house, time.time()))[2]
        owed = f" ({house.debt:,} unpaid tax comes off that)" if house.debt else ""
        text = (f"Sell your {house_title(house)[2:]} for **{value:,}** coins{owed}? "
                f"Safe coins and stored items come back to you, and your trophy shelf is cleared.")

        async def confirmed() -> str:
            paid = await store.sell(redis_client, user_id, time.time())
            return f"Sold your house for **{paid:,}** coins. Everything inside is back with you."

        view = ConfirmView(user_id, "Sell", confirmed)
        view.message = await interaction.followup.send(text, view=view)

    @app_commands.command(name="rob", description="Try to break into someone's house safe (risky!)")
    @app_commands.describe(user="Whose house")
    async def rob(self, interaction: discord.Interaction, user: discord.User):
        if user.id == interaction.user.id or user.bot:
            await interaction.response.send_message("Pick a real target.")
            return
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        robber_id = interaction.user.id

        remaining = await robbery.peek_cooldown(redis_client, robber_id)
        if remaining is not None:
            await interaction.followup.send(
                f"You're laying low after your last attempt. Try again in {_format_seconds(remaining)}.")
            return
        debt = await fines.get_debt(redis_client, robber_id)
        if debt:
            await interaction.followup.send(_in_debt_message(debt))
            return
        target = await store.get(redis_client, user.id, time.time())
        if target is None:
            await interaction.followup.send(f"{user.mention} doesn't own a house.")
            return
        if target.safe_coins < ROB_MIN_SAFE:
            await interaction.followup.send(f"{user.mention}'s safe is basically empty. Not worth it.")
            return

        has_crowbar = (await inventory.get_inventory(redis_client, robber_id)).get(CROWBAR, 0) >= 1
        await robbery.start_cooldown(redis_client, robber_id)
        if pets_defense is not None:
            defense = await pets_defense.maybe_defend(
                redis_client, robber_id, user.id,
                defense_chance_reduction=CROWBAR_DEFENSE_REDUCTION if has_crowbar else 0.0)
            if defense.triggered:
                await interaction.followup.send(
                    f"🐉 {user.mention}'s {defense.species_label} catches you climbing through the window! "
                    f"You're rushed to the hospital and charged a **{defense.fine:,}**-coin medical bill."
                    f"{_debt_note(defense.debt)}")
                return

        result = await store.rob(redis_client, robber_id, user.id, time.time(), random.Random(), has_crowbar)
        if result.outcome == "no_house":
            await interaction.followup.send(f"{user.mention} doesn't own a house.")
        elif result.outcome == "too_little":
            await interaction.followup.send(f"{user.mention}'s safe is basically empty. Not worth it.")
        elif result.outcome == "success":
            await interaction.followup.send(
                f"🥷 You cracked {user.mention}'s safe and got away with **{result.amount:,}** coins! "
                f"It's hot money, so the bank won't take it.")
        else:
            await interaction.followup.send(
                f"🚨 The alarm went off in {user.mention}'s house and you got a **{result.amount:,}**-coin fine."
                f"{_debt_note(result.debt)}")


_house_group = HouseGroup()


async def start_background_tasks(client_: discord.Client, logger) -> None:
    await maid_module.run(logger)


def register(tree: app_commands.CommandTree) -> None:
    tree.add_command(_house_group)
    if sleep.check not in client.extra_checks:
        client.extra_checks.append(sleep.check)
