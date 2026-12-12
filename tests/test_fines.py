"""Fines: /crime, /rob and pet maulings.

Run from the repo root: python -m unittest
"""
import time
import unittest
from unittest import mock

from idiot.features.crypto import portfolio as crypto
from idiot.features.crypto import prices as crypto_prices
from idiot.features.economy import atomic, bank, crime, robbery, treasury, wallet
from idiot.features.meme import lifecycle
from idiot.features.meme import portfolio as meme
from idiot.features.pets import care, defense
from tests.fake_redis import FakeRedis

ME, VICTIM, GUILD = 1, 2, 99


class FineTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        atomic._locks.clear()
        self.r = FakeRedis()
        await self.r.set(treasury.TREASURY_KEY, 100_000_000)
        await crypto_prices.ensure_initialized(self.r)
        patch = mock.patch("random.random", lambda: 0.999)  # always get caught
        patch.start()
        self.addCleanup(patch.stop)

    async def give(self, wallet_coins=0, bank_coins=0, user=ME):
        await wallet.credit_wallet(self.r, user, wallet_coins)
        if bank_coins:
            await bank._write_account(self.r, user, bank_coins, time.time())

    async def balance(self):
        return await wallet.get_balance(self.r, ME)

    def commit(self, name):
        return crime.attempt_crime(self.r, ME, GUILD, name)

    async def rob(self):
        await self.give(1_000, user=VICTIM)
        return await robbery.attempt_robbery(self.r, ME, VICTIM)

    async def test_broke_player_goes_negative(self):
        result = await self.commit("murder")
        self.assertEqual(result.amount, 50)
        self.assertEqual(await self.balance(), -50)
        self.assertEqual(result.debt, 50)

    async def test_fine_bigger_than_the_wallet_takes_the_rest_as_debt(self):
        await self.give(10)
        await self.commit("murder")
        self.assertEqual(await self.balance(), -40)

    async def test_rich_player_pays_a_percent(self):
        await self.give(1_000_000)
        result = await self.commit("murder")
        self.assertEqual(result.amount, 30_000)
        self.assertEqual(await self.balance(), 970_000)
        self.assertEqual(result.debt, 0)

    async def test_hiding_money_in_the_bank_does_not_work(self):
        await self.give(100, 1_000_000)
        result = await self.commit("murder")
        self.assertEqual(result.amount, 30_003)
        self.assertEqual(await self.balance(), 0)
        self.assertEqual(await bank.get_balance(self.r, ME), 1_000_000 - 29_903)

    async def test_hiding_money_in_crypto_does_not_work(self):
        await self.r.set(crypto._holding_key(ME, "STONKCOIN"), "10000")
        await self.commit("murder")
        # 500,000 coins' worth, minus what selling it all would push the price down.
        self.assertAlmostEqual(await self.balance(), -13_674, delta=20)

    async def test_hiding_money_in_the_index_does_not_work(self):
        await self.r.set(crypto._holding_key(ME, "SP500"), "10")
        await self.commit("murder")
        self.assertLess(await self.balance(), -1_000)

    async def add_meme_coin(self, state, honeypot=False):
        coin = lifecycle.CoinRecord(
            symbol="WOOF", name="Woof", state=state, start_price=1.0, circulating_supply=1_000_000,
            volatility=0.3, honeypot=honeypot, queued_at=time.time(),
        )
        with mock.patch.object(lifecycle, "load_coin", mock.AsyncMock(return_value=coin)):
            await meme._adjust_holding(self.r, ME, "WOOF", 100_000)
            await self.r.set("meme:price:WOOF", "1.0")
            await self.commit("murder")

    async def test_hiding_money_in_live_meme_coins_does_not_work(self):
        await self.add_meme_coin("live")
        self.assertAlmostEqual(await self.balance(), -2_523, delta=5)

    async def test_hiding_money_in_dead_meme_coins_does_not_work(self):
        await self.add_meme_coin("dead")
        self.assertEqual(await self.balance(), -3_000)

    async def test_hiding_money_in_launchpad_coins_does_not_work(self):
        await self.add_meme_coin("queued")
        self.assertEqual(await self.balance(), -600)  # 100,000 units at 0.20 each

    async def test_unsellable_meme_coins_do_not_count(self):
        await self.add_meme_coin("live", honeypot=True)
        self.assertEqual(await self.balance(), -50)

    async def test_petty_crime_is_cheaper(self):
        await self.give(1_000_000)
        self.assertEqual((await self.commit("trespassing")).amount, 3_000)

    async def test_every_crime_costs_a_broke_player_something(self):
        for name in crime.CRIME_DEFINITIONS:
            await self.r.set(wallet._wallet_key(ME), 0)
            self.assertGreater((await self.commit(name)).debt, 0, name)

    async def test_no_crime_while_in_debt(self):
        await self.commit("murder")
        result = await self.commit("murder")
        self.assertEqual((result.outcome, result.debt), ("in_debt", 50))
        self.assertEqual(await self.balance(), -50)

    async def test_no_robbing_while_in_debt(self):
        await self.commit("murder")
        self.assertEqual((await self.rob()).outcome, "in_debt")

    async def test_crime_allowed_again_once_paid_off(self):
        await self.commit("murder")
        await wallet.credit_wallet(self.r, ME, 50)
        self.assertEqual((await self.commit("murder")).outcome, "failure")

    async def test_failed_rob_fine(self):
        await self.give(1_000_000)
        self.assertEqual((await self.rob()).amount, 20_000)

    async def test_failed_rob_puts_broke_player_in_debt(self):
        result = await self.rob()
        self.assertEqual((result.amount, result.debt), (50, 50))

    async def maul(self):
        dragon = next(k for k, s in care.PET_SPECIES.items() if s.defense_chance > 0)
        now = time.time()
        pet = care.PetRecord(dragon, now, now, now, now)
        with mock.patch.object(care, "get_pet", mock.AsyncMock(return_value=(pet, None))), \
                mock.patch("random.random", lambda: 0.0):
            return await defense.maybe_defend(self.r, ME, VICTIM)

    async def test_maul_fine(self):
        await self.give(0, 1_000_000)
        result = await self.maul()
        self.assertEqual((result.fine, result.debt), (30_000, 0))

    async def test_maul_puts_broke_player_in_debt(self):
        result = await self.maul()
        self.assertEqual((result.fine, result.debt), (50, 50))

    async def test_cannot_spend_or_bank_while_in_debt(self):
        await self.commit("murder")
        self.assertFalse(await wallet.debit_wallet(self.r, ME, 1))
        self.assertFalse(await bank.deposit(self.r, ME, 1))

    async def test_no_coins_created_or_destroyed(self):
        await self.give(7, 1_000)
        before = 1_007 + await treasury.get_treasury_balance(self.r)
        for _ in range(3):
            await self.rob()
            await self.maul()
        after = await self.balance() + await bank.get_balance(self.r, ME) + await treasury.get_treasury_balance(self.r)
        self.assertEqual(after, before)
        self.assertLess(await self.balance() + await bank.get_balance(self.r, ME), 1_007)
