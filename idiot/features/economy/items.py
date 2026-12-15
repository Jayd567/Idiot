"""The item catalog for the /shop -- what exists to own, what it costs
to buy fresh from the bot, and (for the ones that do something) which id
other packages check for. Structural content, like crime.py's
CRIME_DEFINITIONS or games/trivia.py's question bank: retune prices and
descriptions directly in this file rather than via env vars.

Every item is buyable straight from the bot at a fixed price via
`/shop buy` (see market.py's buy_from_shop() -- a wallet->treasury sink,
same shape as a failed /crime's fine) and, once owned, freely resellable
peer-to-peer through the existing /sell -> /listings -> /buy market at
whatever price the seller wants. The fixed price below is only ever the
FIRST sale. There's also a guaranteed floor in the other direction --
`/shop sellback` (market.py's sell_to_shop()) sells any item straight
back to the bot for ITEM_BUYBACK_FRACTION of that same fixed price, so an
item nobody wants to buy peer-to-peer is never permanently stuck in an
inventory.

`category` is purely a display grouping -- `/shop catalog` shows
everything, `/pet shop` filters down to CATEGORY_PET. There's only ever
ONE catalog and ONE inventory (this file + market.py + inventory.py);
pets/ items.py layers pet-specific meaning (which care action an item
bypasses, species restrictions) on top of the ids defined here rather
than keeping a second item system.

Mechanical items and where they're checked:
  HUNTING_RIFLE/SHOVEL/FARMING_HOE -> owned (never consumed) unlocks
      /hunt, /dig, /farm respectively (activities/commands.py).
  WALLET_SAVER -> passive one-shot shield consumed by /rob on a
      successful attempt against you (economy/commands.py). A Crowbar-
      wielding attacker gets a chance to pry it open instead of just
      bouncing off it -- still consumed either way (economy/commands.py's
      `/rob`, CROWBAR_WALLETSAVER_BYPASS_CHANCE).
  CROWBAR -> owned (never consumed). Gives a flat bonus to your OWN /rob
      success chance (economy/robbery.py's success_chance_bonus), a flat
      reduction to a defended pet's passive maul chance
      (pets/defense.py's defense_chance_reduction), and a chance to break
      through a victim's WalletSaver instead of it blocking you outright
      (economy/commands.py's `/rob`). All three checked in
      economy/commands.py's `/rob`, since that's the one file allowed to
      know about both economy/ and pets/.
  LUCKY_TRINKET -> /use starts a timed +% boost on every GAMBLING win
      (economy/buffs.py, applied in gambling/wagering.py).
  PRODUCTIVITY_PILL -> /use arms a one-shot +% boost on your NEXT
      faucet payout (/work, /beg, /crime, any games/ or activities/
      win) -- anything that isn't a gamble (economy/buffs.py).
  OFFSHORE_ACCOUNT -> owned (never consumed), permanently reduces the
      dynamic tax YOU pay whenever you're the one being taxed
      (economy/taxes.py's apply_tax()).
  IDIOT_IDOL/IDIOT_CROWN -> collectibles with no mechanical effect, but
      not invisible either -- prestige_badge() below surfaces them as a
      short emoji prefix on /balance, /richest, and anywhere else that
      shows off someone's name.
  COLLAR/LEASH/KIBBLE/WATER/TOYS/CATNIP/MICROCHIP/DOG_TREATS/
      CAT_TREATS -> pet items, meaning defined in pets/items.py and
      acted on by pets/care.py; economy/ itself doesn't know what a
      pet is.
"""
from dataclasses import dataclass

CATEGORY_GENERAL = "general"
CATEGORY_PET = "pet"

HUNTING_RIFLE = "hunting_rifle"
SHOVEL = "shovel"
FARMING_HOE = "farming_hoe"
WALLET_SAVER = "wallet_saver"
LUCKY_TRINKET = "lucky_trinket"
IDIOT_IDOL = "idiot_idol"
IDIOT_CROWN = "idiot_crown"
CROWBAR = "crowbar"
PRODUCTIVITY_PILL = "productivity_pill"
OFFSHORE_ACCOUNT = "offshore_account"

COLLAR = "collar"
LEASH = "leash"
KIBBLE = "kibble"
WATER = "water"
TOYS = "toys"
CATNIP = "catnip"
MICROCHIP = "microchip"
DOG_TREATS = "dog_treats"
CAT_TREATS = "cat_treats"

# Factory materials and goods (see features/factory/). Never sold in /shop:
# materials only come from /dig, /farm and /hunt, crates only from factories.
SCRAP_METAL = "scrap_metal"
TIMBER = "timber"
LEATHER = "leather"
CRATE_TIERS = {1: "crate_1", 2: "crate_2", 3: "crate_3"}

# Fishing (see features/fishing/). Bait is bought in packs with /tacklebox.
FISHING_ROD = "fishing_rod"
BAIT_WORMS = "bait_worms"
BAIT_MINNOWS = "bait_minnows"
BAIT_FLIES = "bait_flies"
BAIT_SHRIMP = "bait_shrimp"
BAIT_SQUID = "bait_squid"
BAIT_LURES = "bait_lures"
HOOK_SMALL = "hook_small"
HOOK_MEDIUM = "hook_medium"
HOOK_LARGE = "hook_large"
HOOK_CIRCLE = "hook_circle"
BOBBER_FLOAT = "bobber_float"
BOBBER_SLIP = "bobber_slip"
BOBBER_SINKER = "bobber_sinker"


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    emoji: str
    description: str
    price: int
    category: str = CATEGORY_GENERAL
    buyable: bool = True


_CATALOG = [
    Item(
        HUNTING_RIFLE, "Hunting Rifle", "🔫",
        "Never consumed -- own one and /hunt is open to you.",
        1_500,
    ),
    Item(
        SHOVEL, "Shovel", "🪏",
        "Never consumed -- own one and /dig is open to you.",
        800,
    ),
    Item(
        FARMING_HOE, "Farming Hoe", "🌾",
        "Never consumed -- own one and /farm is open to you.",
        1_200,
    ),
    Item(
        FISHING_ROD, "Fishing Rod", "🎣",
        "Never consumed -- own one and /fish is open to you. Each cast uses one bait.",
        1_000,
    ),
    Item(
        WALLET_SAVER, "WalletSaver", "🛡️",
        "Sits quietly in your inventory. The next time someone tries to rob "
        "you, it's consumed automatically and the robbery is blocked outright "
        "-- one save per WalletSaver owned. A Crowbar-wielding robber has a "
        "chance to pry it open instead, but it's still used up either way.",
        6_000,
    ),
    Item(
        LUCKY_TRINKET, "Lucky Trinket", "🍀",
        "Use it with /use to burn one and start a temporary luck boost on "
        "every gambling win, capped at a flat bonus per win so it can't turn "
        "one huge bet into an outsized payday (see /use for the exact numbers).",
        3_000,
    ),
    Item(
        CROWBAR, "Crowbar", "🔨",
        "Never consumed -- own one and every /rob you attempt gets a flat "
        "success-chance bonus, a chance to pry open a target's WalletSaver "
        "instead of bouncing off it, and a flat reduction to a defended pet's "
        "passive maul chance. Doesn't change anything about being robbed "
        "yourself.",
        4_000,
    ),
    Item(
        PRODUCTIVITY_PILL, "ProductivityPill", "💊",
        "Use it with /use to burn one and boost your NEXT payout from "
        "/work, /beg, /crime, or any mini-game/activity win -- anything "
        "that isn't a gamble -- capped at a flat bonus per use so a lucky "
        "big win (like a great /farm cash-out) can't turn it into an "
        "outsized payday. One-shot: it applies to the very next one and "
        "then it's gone, however long that takes.",
        800,
    ),
    Item(
        OFFSHORE_ACCOUNT, "Offshore Account", "🏝️",
        "Never consumed -- own one and the dynamic server tax you personally "
        "pay (on market sales, gambling wins, crypto cash-outs, and /pay) "
        "is permanently reduced, forever, on every future taxable transaction. "
        "Everyone else's tax rate is unaffected. Priced like the permanent, "
        "compounding advantage it is, not like a one-time convenience.",
        300_000,
    ),
    Item(
        IDIOT_IDOL, "Idiot Idol", "🗿",
        "A absurdly rare statue carved in the bot's own image. Purely "
        "bragging rights -- no mechanical effect.",
        250_000,
    ),
    Item(
        IDIOT_CROWN, "Idiot Crown", "👑",
        "The single most expensive flex in the game. Purely bragging "
        "rights -- no mechanical effect, just the price tag.",
        1_000_000,
    ),

    # --- Pet items (see pets/items.py for what each one actually does) ---
    Item(
        COLLAR, "Collar", "🔗",
        "Never consumed. Own one (plus a Leash) and /pet walk is open to you.",
        300, category=CATEGORY_PET,
    ),
    Item(
        LEASH, "Leash", "🦮",
        "Never consumed. Needs a Collar too -- own both and /pet walk is "
        "open to you.",
        600, category=CATEGORY_PET,
    ),
    Item(
        KIBBLE, "Kibble", "🥫",
        "Use with /pet use to instantly feed your pet, even on cooldown.",
        40, category=CATEGORY_PET,
    ),
    Item(
        WATER, "Water", "💧",
        "Use with /pet use to instantly wash your pet, even on cooldown.",
        30, category=CATEGORY_PET,
    ),
    Item(
        TOYS, "Toys", "🧸",
        "Use with /pet use to instantly play with your pet, even on cooldown.",
        60, category=CATEGORY_PET,
    ),
    Item(
        CATNIP, "Catnip", "🌿",
        "Cats only. Use with /pet use for an instant, extra-enthusiastic "
        "play session, even on cooldown.",
        90, category=CATEGORY_PET,
    ),
    Item(
        DOG_TREATS, "Dog Treats", "🦴",
        "Dogs only. Use with /pet use for an instant play session AND a "
        "free feeding at the same time, even on cooldown.",
        80, category=CATEGORY_PET,
    ),
    Item(
        CAT_TREATS, "Cat Treats", "🐟",
        "Cats only. Use with /pet use for an instant play session AND a "
        "free feeding at the same time, even on cooldown.",
        80, category=CATEGORY_PET,
    ),
    Item(
        MICROCHIP, "Microchipping", "💉",
        "Use with /pet use to permanently protect your CURRENT pet from "
        "ever running away or dying of neglect. One-time, and it doesn't "
        "carry over to a future pet if you ever release this one.",
        2_500, category=CATEGORY_PET,
    ),

    Item(SCRAP_METAL, "Scrap Metal", "🔩", "Found with /dig. Builds and repairs factories.", 0, buyable=False),
    Item(TIMBER, "Timber", "🪵", "Found with /farm. Builds factories.", 0, buyable=False),
    Item(LEATHER, "Leather", "🟫", "Found with /hunt. Builds factories.", 0, buyable=False),
    Item(BAIT_WORMS, "Worms", "🪱", "Bait for /fish, one per cast. Buy packs with /tacklebox buy.", 6, buyable=False),
    Item(BAIT_MINNOWS, "Minnows", "🐟", "Bait for fish that hunt smaller fish.", 6, buyable=False),
    Item(BAIT_FLIES, "Flies", "🪰", "Bait for fish that take insects.", 6, buyable=False),
    Item(BAIT_SHRIMP, "Shrimp", "🦐", "Bait for fish that eat crustaceans and plankton.", 6, buyable=False),
    Item(BAIT_SQUID, "Squid", "🦑", "Bait for fish that hunt squid.", 6, buyable=False),
    Item(BAIT_LURES, "Lures", "🎏", "Bait for big predators.", 6, buyable=False),
    Item(HOOK_SMALL, "Small Hook", "🪝", "For fish under half a kilo. Bought once with /tacklebox buy.", 150, buyable=False),
    Item(HOOK_MEDIUM, "Medium Hook", "🪝", "For fish up to 5 kg. Bought once with /tacklebox buy.", 250, buyable=False),
    Item(HOOK_LARGE, "Large Hook", "🪝", "For fish up to 50 kg. Bought once with /tacklebox buy.", 400, buyable=False),
    Item(HOOK_CIRCLE, "Circle Hook", "🪝", "For the really big ones. Bought once with /tacklebox buy.", 600, buyable=False),
    Item(BOBBER_FLOAT, "Float", "🔴", "Keeps the bait near the surface.", 150, buyable=False),
    Item(BOBBER_SLIP, "Slip Bobber", "🟠", "Holds the bait at mid depth.", 300, buyable=False),
    Item(BOBBER_SINKER, "Sinker", "⚫", "Takes the bait to the bottom.", 300, buyable=False),

    # The price is what a crate sells for at a calm market (factory/shifts.py's TIER_VALUE).
    Item(CRATE_TIERS[1], "Crate ★", "📦", "Made in a factory. Sell with /factory sell.", 7, buyable=False),
    Item(CRATE_TIERS[2], "Crate ★★", "📦", "Made in a factory. Sell with /factory sell.", 10, buyable=False),
    Item(CRATE_TIERS[3], "Crate ★★★", "📦", "Made in a factory. Sell with /factory sell.", 13, buyable=False),
]

ITEMS: dict[str, Item] = {item.id: item for item in _CATALOG}


def get_item(item_id: str) -> Item | None:
    return ITEMS.get(item_id)


def format_catalog(category: str | None = None) -> str:
    """All items by default; pass category=CATEGORY_PET (etc.) to filter
    down to just one grouping -- see /pet shop's use of this."""
    items = [i for i in ITEMS.values() if i.buyable and (category is None or i.category == category)]
    return "\n".join(
        f"{item.emoji} **{item.name}** (`{item.id}`) — **{item.price:,}** coins\n{item.description}"
        for item in items
    )


# Idiot Idol and Idiot Crown were pure "bragging rights" items with
# nowhere to actually brag: owning one looked exactly the same as owning
# a bag of Kibble everywhere except the flat text list in /inventory.
# This is the fix -- a short emoji prefix any command can stick in front
# of someone's name (see economy/commands.py's balance()/richest()) so
# the flex is actually visible somewhere a THIRD party would see it, not
# just buried in the owner's own /inventory. Ordered crown-first so a
# player who owns both doesn't have the cheaper badge lead.
_PRESTIGE_BADGES: dict[str, str] = {
    IDIOT_CROWN: "👑",
    IDIOT_IDOL: "🗿",
}


def prestige_badge(inventory: dict[str, int]) -> str:
    """Returns e.g. "👑🗿 " (badges then a trailing space) for whichever
    prestige items the given inventory dict shows as owned, or "" if
    none -- callers just do f"{prestige_badge(inv)}{mention}" and get the
    right thing either way."""
    badges = "".join(emoji for item_id, emoji in _PRESTIGE_BADGES.items() if inventory.get(item_id, 0) >= 1)
    return f"{badges} " if badges else ""
