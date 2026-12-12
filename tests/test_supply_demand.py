"""Supply and demand in the crypto and meme markets.

Run from the repo root: python -m unittest
"""
import time
import unittest
from unittest import mock

from idiot.features.crypto import portfolio as crypto
from idiot.features.crypto import prices as crypto_prices
from idiot.features.economy import atomic, treasury, wallet
from idiot.features.meme import lifecycle
from idiot.features.meme import portfolio as meme
from idiot.features.meme import prices as meme_prices
from tests.fake_redis import FakeRedis

ME, FRIEND, GUILD = 1, 2, 99
START = 5_000_000


class MarketTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        atomic._locks.clear()
        self.r = FakeRedis()
        for user in (ME, FRIEND):
            await wallet.credit_wallet(self.r, user, START)
        await self.r.set(treasury.TREASURY_KEY, 100_000_000)
        await crypto_prices.ensure_initialized(self.r)

        # No tax and no random walk, so only trading moves anything.
        for target, value in (
            ("idiot.features.economy.taxes._rate_for_balance", lambda balance: 0.0),
            ("random.gauss", lambda mean, deviation: 0.0),
            ("random.random", lambda: 0.999),
        ):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)

    async def balance(self, user=ME):
        return await wallet.get_balance(self.r, user)

    async def total_coins(self):
        return await self.balance(ME) + await self.balance(FRIEND) + await treasury.get_treasury_balance(self.r)


class CryptoTest(MarketTest):
    def price(self, symbol):
        return crypto_prices.get_price(self.r, symbol)

    def buy(self, symbol, coins, user=ME):
        return crypto.buy(self.r, user, GUILD, symbol, coins)

    def sell(self, symbol, units=1e9, user=ME):
        return crypto.sell(self.r, user, GUILD, symbol, units)

    async def test_buying_raises_the_price(self):
        before = await self.price("NEWBCOIN")
        await self.buy("NEWBCOIN", 50_000)
        self.assertAlmostEqual(await self.price("NEWBCOIN") / before, 1.20, delta=0.02)

    async def test_selling_lowers_the_price(self):
        await self.buy("NEWBCOIN", 50_000)
        before = await self.price("NEWBCOIN")
        await self.sell("NEWBCOIN")
        self.assertLess(await self.price("NEWBCOIN"), before * 0.9)

    async def test_selling_dust_keeps_the_holding(self):
        await self.buy("MORONCOIN", 100)
        held = await crypto.get_holding(self.r, ME, "MORONCOIN")
        result = await self.sell("MORONCOIN", 0.01)
        self.assertEqual(result.outcome, "too_small")
        self.assertEqual(await crypto.get_holding(self.r, ME, "MORONCOIN"), held)

    async def test_dry_treasury_refuses_the_sell(self):
        await self.buy("MORONCOIN", 100)
        held = await crypto.get_holding(self.r, ME, "MORONCOIN")
        await self.r.set(treasury.TREASURY_KEY, 0)
        result = await self.sell("MORONCOIN")
        self.assertEqual(result.outcome, "treasury_dry")
        self.assertEqual(await crypto.get_holding(self.r, ME, "MORONCOIN"), held)

    async def test_safe_coin_is_harder_to_move_than_risky_coin(self):
        stonk, newb = await self.price("STONKCOIN"), await self.price("NEWBCOIN")
        stonk_result = await self.buy("STONKCOIN", 50_000)
        newb_result = await self.buy("NEWBCOIN", 50_000)
        self.assertLess(stonk_result.new_price / stonk, newb_result.new_price / newb)

    async def test_round_trip_alone_never_profits(self):
        for symbol in ("NEWBCOIN", "STONKCOIN", "SP500"):
            with self.subTest(symbol):
                before = await self.balance()
                await self.buy(symbol, 40_000)
                await self.sell(symbol)
                after = await self.balance()
                self.assertLessEqual(after, before)
                self.assertGreater(after, before - 10)

    async def test_splitting_a_buy_gets_no_better_deal(self):
        whole = await self.buy("NEWBCOIN", 40_000)
        await self.sell("NEWBCOIN")
        parts = [await self.buy("NEWBCOIN", 10_000, FRIEND) for _ in range(4)]
        self.assertAlmostEqual(sum(p.units for p in parts), whole.units, delta=1)

    async def test_pumping_a_coin_to_sell_the_index_never_profits(self):
        before = await self.balance()
        await self.buy("SP500", 100_000)
        await self.buy("MORONCOIN", 100_000)
        await self.sell("SP500")
        await self.sell("MORONCOIN")
        self.assertLessEqual(await self.balance(), before)

    async def test_buying_after_a_friend_pays_more_and_lets_them_profit(self):
        before = await self.balance()
        await self.buy("NEWBCOIN", 40_000)
        await self.buy("NEWBCOIN", 40_000, FRIEND)
        await self.sell("NEWBCOIN")
        self.assertGreater(await self.balance(), before)

    async def test_pump_fades_by_half_in_two_hours(self):
        start = await self.price("NEWBCOIN")
        await self.buy("NEWBCOIN", 50_000)
        pumped = await self.price("NEWBCOIN")
        for _ in range(24):  # 24 ticks x 5 minutes
            await crypto_prices.tick_prices(self.r)
        self.assertAlmostEqual(await self.price("NEWBCOIN"), (start * pumped) ** 0.5, places=4)

    async def test_buy_past_hourly_limit_is_refused_and_costs_nothing(self):
        result = await self.buy("NEWBCOIN", 400_000)
        self.assertEqual(result.outcome, "impact_limit")
        self.assertGreater(result.max_coins, 0)
        self.assertEqual(await self.balance(), START)
        self.assertEqual((await self.buy("NEWBCOIN", result.max_coins)).outcome, "success")

    async def test_hourly_limit_counts_every_trade_but_only_yours(self):
        limit = (await self.buy("NEWBCOIN", 400_000)).max_coins
        await self.buy("NEWBCOIN", limit)
        self.assertEqual((await self.buy("NEWBCOIN", 5_000)).outcome, "impact_limit")
        self.assertEqual((await self.buy("NEWBCOIN", 5_000, FRIEND)).outcome, "success")

    async def test_index_counts_toward_each_coins_hourly_limit(self):
        limit = (await self.buy("NEWBCOIN", 400_000)).max_coins
        await self.buy("NEWBCOIN", limit)
        self.assertEqual((await self.buy("SP500", 100_000)).outcome, "impact_limit")

    async def test_oversized_sell_sells_what_the_limit_allows(self):
        await crypto._adjust_holding(self.r, ME, "NEWBCOIN", 10_000_000)
        result = await self.sell("NEWBCOIN")
        self.assertEqual(result.outcome, "success")
        self.assertTrue(result.limited)
        self.assertAlmostEqual(await crypto.get_holding(self.r, ME, "NEWBCOIN"), 10_000_000 - result.units, places=2)
        self.assertEqual((await self.sell("NEWBCOIN")).outcome, "impact_limit")

    async def test_trading_creates_no_coins(self):
        before = await self.total_coins()
        await self.buy("SP500", 100_000)
        await self.buy("NEWBCOIN", 40_000)
        await self.sell("SP500")
        self.assertEqual(await self.total_coins(), before)

    async def test_failed_payment_does_not_move_the_price(self):
        before = await self.price("NEWBCOIN")
        result = await self.buy("NEWBCOIN", 50_000, user=12345)
        self.assertEqual(result.outcome, "insufficient_funds")
        self.assertEqual(await self.price("NEWBCOIN"), before)


class MemeTest(MarketTest):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.coin = lifecycle.CoinRecord(
            symbol="TestRug", name="TestRug", state="queued", start_price=10.0,
            circulating_supply=1_000_000, volatility=0.3, honeypot=False, queued_at=time.time(),
        )
        await lifecycle._add_to_live_roster(self.r, self.coin, 10.0)

    def price(self):
        return meme_prices.get_coin_price(self.r, "TestRug")

    def buy(self, coins, user=ME):
        return meme.buy(self.r, user, GUILD, "TestRug", coins)

    def sell(self, units=1e9, user=ME):
        return meme.sell(self.r, user, GUILD, "TestRug", units)

    async def test_buying_raises_and_selling_lowers_the_price(self):
        await self.buy(50_000)
        pumped = await self.price()
        self.assertGreater(pumped, 11)
        await self.sell()
        self.assertLess(await self.price(), pumped)

    async def test_round_trip_alone_never_profits(self):
        await self.buy(50_000)
        await self.sell()
        self.assertLessEqual(await self.balance(), START)
        self.assertGreater(await self.balance(), START - 10)

    async def test_pump_fades(self):
        await self.buy(50_000)
        pumped = await self.price()
        for _ in range(20):
            await meme_prices.tick_all_live_coins(self.r)
        self.assertLess(await self.price(), pumped)
        self.assertGreater(await self.price(), 10)

    async def test_hourly_limit_refuses_huge_buy(self):
        self.assertEqual((await self.buy(500_000)).outcome, "impact_limit")
        self.assertEqual(await self.balance(), START)

    async def test_rug_pull_wipes_out_a_pump(self):
        await self.buy(50_000)
        with mock.patch.object(lifecycle, "roll_new_coin", mock.AsyncMock()):
            await lifecycle.crash_coin(self.r, "TestRug")
        self.assertAlmostEqual(await self.price(), 0.01)

    async def test_monthly_retirement_does_not_freeze_a_pump(self):
        await self.buy(50_000)
        with mock.patch.object(lifecycle, "roll_new_coin", mock.AsyncMock()):
            self.assertTrue(await lifecycle.maybe_monthly_reset(self.r))
        self.assertAlmostEqual(await self.price(), 10.0)
        await self.sell()  # retired coins sell flat
        self.assertAlmostEqual(await self.price(), 10.0)

    async def test_slippage_fee_creates_no_coins(self):
        await self.buy(50_000)
        await self.r.set("meme:last_move:TestRug", "0.5")
        before = await self.total_coins()
        result = await self.sell()
        self.assertGreater(result.fee_coins, 0)
        self.assertEqual(await self.total_coins(), before)


class WhaleAlertTest(unittest.TestCase):
    def alert(self, new_price, name="Bob"):
        from idiot.features.economy import price_impact
        return price_impact.whale_alert(name, "MoronCoin", 400_000, 100.0, new_price)

    def test_big_dump_and_pump_are_announced(self):
        self.assertIn("dumped 400,000", self.alert(70.0))
        self.assertIn("-30%", self.alert(70.0))
        self.assertIn("bought 400,000", self.alert(130.0))

    def test_small_trade_is_not_announced(self):
        self.assertIsNone(self.alert(105.0))

    def test_name_cannot_inject_markdown(self):
        self.assertIn(r"\*\*Bob", self.alert(70.0, "**Bob"))


if __name__ == "__main__":
    unittest.main()
