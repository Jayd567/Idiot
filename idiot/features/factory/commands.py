"""/factory: build a factory, run shifts, sell what it makes.
/monopoly and /monopolies: two players merging their factories.

While someone is in a monopoly, /factory start, status, collect and repair
work on the monopoly instead of their own (frozen) factory."""
import time

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import treasury

from . import market, monopoly, names, shifts, store
from .store import Refused
from .views import CollectView, InviteView, crates_text, status_embed

_HOURS = [app_commands.Choice(name=f"{hours} hours", value=hours) for hours in shifts.SHIFTS]
_TIERS = [app_commands.Choice(name="★" * tier, value=tier) for tier in (3, 2, 1)]


async def _open(interaction: discord.Interaction):
    """Defers and returns the Redis client, or answers and returns None."""
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return None
    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Factories aren't set up on this bot right now (Redis isn't installed/configured).")
    return redis_client


def _title(factory: store.Factory) -> str:
    return f"🏭 {factory.name}" if factory.name else "🏭 Unnamed factory (rename it with `/factory rename`)"


class FactoryGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="factory", description="Build a factory that makes crates while you're away")

    @app_commands.command(name="build", description=f"Build a Small factory ({shifts.SIZES['small'].price:,} coins)")
    @app_commands.describe(name="Your factory's name. It can't be changed later.")
    async def build(self, interaction: discord.Interaction, name: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        clean, reason = await names.check_name(name, interaction.guild.id)
        if clean is None:
            await interaction.followup.send(reason)
            return
        try:
            await store.build(redis_client, interaction.user.id, clean, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(
            f"🏭 **{clean}** is built. Hire a crew and start a shift with `/factory start`."
        )

    @app_commands.command(name="upgrade", description="Upgrade your factory to the next size")
    async def upgrade(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            factory = await store.upgrade(redis_client, interaction.user.id, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        size = shifts.SIZES[factory.size]
        await interaction.followup.send(f"🏭 **{factory.name}** is now {size.name}. Your crew can be up to {size.max_crew} workers.")

    @app_commands.command(name="start", description="Pay wages and supplies and start a shift")
    @app_commands.describe(workers="How many workers to hire", hours="Longer shifts make more, but worse, crates and tire the crew")
    @app_commands.choices(hours=_HOURS)
    async def start(self, interaction: discord.Interaction, workers: app_commands.Range[int, 1, 20],
                    hours: app_commands.Choice[int]):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        scalar = await treasury.get_economy_scalar(redis_client)
        now = time.time()
        try:
            if await monopoly.of_user(redis_client, interaction.user.id):
                works = await monopoly.start(redis_client, interaction.user.id, workers, hours.value, scalar, now)
            else:
                works = await store.start(redis_client, interaction.user.id, workers, hours.value, scalar, now)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        shift = works.shift
        tired = f" Your crew is still {'tired' if works.tiredness == 1 else 'exhausted'}." if works.tiredness else ""
        await interaction.followup.send(
            f"Shift started: {shift.workers} workers for {shift.hours} hours, making {'★' * shift.tier} crates. "
            f"Wages and supplies cost **{shift.cost:,}** coins. Done <t:{int(now + shift.length)}:R>.{tired}"
        )

    @app_commands.command(name="status", description="Check on your factory")
    async def status(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        factory = await store.load(redis_client, interaction.user.id)
        if factory is None:
            await interaction.followup.send("You don't have a factory yet. Build one with `/factory build`.")
            return
        now = time.time()
        merged = await monopoly.of_user(redis_client, interaction.user.id)
        if merged:
            await interaction.followup.send(embed=await _monopoly_embed(redis_client, merged, now))
            return
        progress = store.progress(factory, now)
        cost = store.repair_cost(factory, now) if progress.state == "broken" else None
        factor = await market.price_factor(redis_client, now)
        subtitle = shifts.SIZES[factory.size].name
        await interaction.followup.send(embed=status_embed(_title(factory), subtitle, factory, progress, factor, now, cost))

    @app_commands.command(name="collect", description="Collect the crates your factory has made")
    async def collect(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        now = time.time()
        user_id, guild_id = interaction.user.id, interaction.guild.id
        try:
            merged = await monopoly.of_user(redis_client, user_id)
            if merged:
                crates, total = await monopoly.collect(redis_client, user_id, now)
                depth = monopoly.DEPTH

                async def sell(at):
                    return await monopoly.sell_collected(redis_client, user_id, guild_id, crates, at)
            else:
                crates = total = await store.collect(redis_client, user_id, now)
                depth = market.MARKET_DEPTH

                async def sell(at):
                    return await market.sell(redis_client, user_id, guild_id, crates, at)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        if not total:
            await interaction.followup.send("Nothing to collect yet.")
            return
        text = f"Collected {crates_text(total)} crates"
        if merged:
            partner = monopoly.partner_of(merged, user_id)
            text += f". Your share is {crates_text(crates)}; the rest went to <@{partner}>'s inventory"
        if not crates:
            await interaction.followup.send(text + ".", allowed_mentions=discord.AllowedMentions.none())
            return
        worth = await market.quote(redis_client, crates, now, depth)
        view = CollectView(user_id, sell)
        view.message = await interaction.followup.send(
            f"{text}. Yours are worth about **{worth:,}** coins right now.",
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="sell", description="Sell crates from your inventory")
    @app_commands.describe(tier="Only this quality (all by default)", amount="How many (all by default)")
    @app_commands.choices(tier=_TIERS)
    async def sell(self, interaction: discord.Interaction, tier: app_commands.Choice[int] | None = None,
                   amount: app_commands.Range[int, 1] | None = None):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        owned = await market.owned_crates(redis_client, interaction.user.id)
        if tier is not None:
            owned = {tier.value: owned[tier.value]} if tier.value in owned else {}
        if amount is not None:
            # A total, taken from the best crates first.
            picked, left = {}, amount
            for t in sorted(owned, reverse=True):
                if left <= 0:
                    break
                picked[t] = min(owned[t], left)
                left -= picked[t]
            owned = picked
        if not owned:
            await interaction.followup.send("You don't have any of those crates.")
            return
        coins = await market.sell(redis_client, interaction.user.id, interaction.guild.id, owned, time.time())
        if coins:
            await interaction.followup.send(f"Sold for **{coins:,}** coins.")
        else:
            await interaction.followup.send("The treasury or this server's daily quota can't pay right now. Try again later.")

    @app_commands.command(name="repair", description="Fix a broken-down factory")
    @app_commands.describe(use_part="Use 1 Scrap Metal instead of coins")
    async def repair(self, interaction: discord.Interaction, use_part: bool = False):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            if await monopoly.of_user(redis_client, interaction.user.id):
                coins = await monopoly.repair(redis_client, interaction.user.id, use_part, time.time())
            else:
                coins = await store.repair(redis_client, interaction.user.id, use_part, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        paid = "1 Scrap Metal" if use_part else f"**{coins:,}** coins"
        await interaction.followup.send(f"🔧 Fixed for {paid}. The shift picks up where it stopped.")

    @app_commands.command(name="rename", description="Name your factory again after an admin reset it")
    async def rename(self, interaction: discord.Interaction, name: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        clean, reason = await names.check_name(name, interaction.guild.id)
        if clean is None:
            await interaction.followup.send(reason)
            return
        try:
            await store.rename(redis_client, interaction.user.id, clean)
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(f"🏭 Your factory is now **{clean}**. This one's permanent too.")

    @app_commands.command(name="resetname", description="Clear someone's factory name so they pick a new one")
    @app_commands.default_permissions(manage_guild=True)
    async def resetname(self, interaction: discord.Interaction, member: discord.Member):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await store.reset_name(redis_client, member.id)
        except Refused:
            await interaction.followup.send(f"{member.display_name} doesn't have a factory.")
            return
        await interaction.followup.send(
            f"Cleared {member.display_name}'s factory name. They can pick a new one once with `/factory rename`.",
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def _monopoly_embed(redis_client, merged: monopoly.Monopoly, now: float) -> discord.Embed:
    progress = store.progress(merged, now, monopoly.MONOPOLY_BONUS)
    cost = store.repair_cost(merged, now) if progress.state == "broken" else None
    factor = await market.price_factor(redis_client, now)
    split = monopoly.shares(merged, now)
    owners = " & ".join(f"<@{owner}> {round(split[owner] * 100)}%" for owner in merged.owners)
    crew = await monopoly.crew_limit(redis_client, merged)
    embed = status_embed(f"🏢 {merged.name}", f"Monopoly · up to {crew} workers", merged, progress, factor, now, cost)
    embed.add_field(name="Owners (share of crates)", value=owners, inline=False)
    embed.set_footer(text=f"Sold {merged.sold_total:,} coins of crates so far")
    return embed


class MonopolyGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="monopoly", description="Merge your factory with another player's")

    @app_commands.command(name="invite", description="Ask another player to merge factories with you")
    @app_commands.describe(member="Who to merge with", name="The monopoly's name. It can't be changed while you're merged.")
    async def invite(self, interaction: discord.Interaction, member: discord.Member, name: str):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        clean, reason = await names.check_name(name, interaction.guild.id)
        if clean is None:
            await interaction.followup.send(reason)
            return
        reason = await monopoly.can_merge(redis_client, interaction.user, member, time.time())
        if reason:
            await interaction.followup.send(reason)
            return
        view = InviteView(redis_client, interaction.user, member, clean, interaction.guild.id)
        view.message = await interaction.followup.send(
            f"{member.mention}, {interaction.user.mention} wants to merge factories into **{clean}**. "
            f"You'd share one crew, get {round((monopoly.MONOPOLY_BONUS - 1) * 100)}% more crates, "
            "and split the crates by what each of you pays toward shifts.",
            view=view,
            allowed_mentions=discord.AllowedMentions(users=[member]),
        )

    @app_commands.command(name="status", description="Check on your monopoly")
    async def status(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        merged = await monopoly.of_user(redis_client, interaction.user.id)
        if merged is None:
            await interaction.followup.send("You're not in a monopoly. Start one with `/monopoly invite`.")
            return
        await interaction.followup.send(
            embed=await _monopoly_embed(redis_client, merged, time.time()),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="leave", description="Split the monopoly back into two factories")
    async def leave(self, interaction: discord.Interaction):
        redis_client = await _open(interaction)
        if redis_client is None:
            return
        try:
            await monopoly.leave(redis_client, interaction.user.id, time.time())
        except Refused as refused:
            await interaction.followup.send(str(refused))
            return
        await interaction.followup.send(
            "The monopoly is split up. You both have your own factories back, and any crates left inside "
            "went to each of you by share."
        )


@app_commands.command(name="monopolies", description="This server's monopolies, by sales")
async def monopolies_cmd(interaction: discord.Interaction):
    redis_client = await _open(interaction)
    if redis_client is None:
        return
    board = await monopoly.leaderboard(redis_client, interaction.guild.id)
    if not board:
        await interaction.followup.send("No monopolies here yet. Start one with `/monopoly invite`.")
        return
    lines = [
        f"**{place}.** {merged.name} — <@{merged.owners[0]}> & <@{merged.owners[1]}> · {total:,} coins sold"
        for place, (merged, total) in enumerate(board, start=1)
    ]
    embed = discord.Embed(title="🏢 Monopolies", description="\n".join(lines), color=discord.Color.dark_teal())
    await interaction.followup.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


_factory_group = FactoryGroup()
_monopoly_group = MonopolyGroup()


def register(tree: app_commands.CommandTree) -> None:
    tree.add_command(_factory_group)
    tree.add_command(_monopoly_group)
    tree.add_command(monopolies_cmd)
