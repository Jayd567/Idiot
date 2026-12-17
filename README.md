# Idiot

A Discord bot that roasts your server, joins your calls, runs a fake economy, and moderates chat. Replies are powered by Claude.

- **Chat:** mention the bot and it answers. It can read images, GIFs, links, and voice messages.
- **Voice:** `/joincall`, then say "hey idiot".
- **Economy:** jobs, crime, gambling, minigames, pets, and fake crypto.
- **Moderation:** scores messages with Gemini, then deletes or flags the bad ones (optional).

## Quick start

**On Windows, run `onboarding.bat`.** It installs anything missing (asking first), asks for your keys and fills in both `.env` files, then offers to start the bot. Run it again any time to change an answer.

To set it up by hand instead, you need Python 3.10+, Node.js 22.12+, FFmpeg, Redis, and Git. In the [Discord developer portal](https://discord.com/developers/applications), turn on the **Message Content** intent for your bot.

```sh
pip install -r requirements.txt
cp .env.example .env

cd idiot-voice
npm install
cp .env.example .env
```

Fill in both `.env` files, then start everything:

- **Windows:** run `start.bat`. It expects Redis to be installed in WSL.
- **Anything else:** start Redis, run `python bot.py`, then run `npm run dev` inside `idiot-voice`.

---

## Configuration

| Variable | File | Needed? | What it does |
| --- | --- | --- | --- |
| `DISCORD_TOKEN` | both | Yes | Bot token. Use the same one in both files. |
| `ANTHROPIC_API_KEY` | `.env` | Yes | Claude replies |
| `DEV_GUILD_ID` | `idiot-voice/.env` | For voice | ID of the server that gets `/joincall` |
| `GEMINI_API_KEY` | `.env` | No | Turns on moderation |
| `CLAUDE_MODEL` | `.env` | No | Defaults to `claude-haiku-4-5` |
| `MENTION_HOURLY_BUDGET_USD` | `.env` | No | Claude spend per user per hour. Defaults to `0.05`. |
| `DISCORD_CLIENT_SECRET` | `.env` | For the dashboard | Lets you log in to the dashboard with Discord |
| `DASHBOARD_OWNER_ID` | `.env` | For the dashboard | Your Discord user ID. Nobody else can log in. |
| `DASHBOARD_PORT` | `.env` | No | Defaults to `8080` |
| `MEMBERS_INTENT` | `.env` | No | `true` lets the bot see members join, for raid detection. Turn on Server Members Intent in the Developer Portal first, or the bot won't log in. |

More settings live in `idiot/config.py` and each feature's `config.py`.

## Dashboard

A control panel at `http://localhost:8080`, only reachable from the computer running the bot.

1. In the [Discord developer portal](https://discord.com/developers/applications), open your bot, go to **OAuth2**, and add `http://localhost:8080/auth/callback` under **Redirects**.
2. Copy the **Client Secret** into `DISCORD_CLIENT_SECRET`.
3. Put your own Discord user ID in `DASHBOARD_OWNER_ID` (turn on Developer Mode, right-click yourself, **Copy User ID**).
4. Restart the bot and open the page. Use `localhost`, not `127.0.0.1`, or the login won't stick.

If the bot logs "couldn't open port 8080", something else on the computer has that port. Set `DASHBOARD_PORT` to another number, such as 8090, and use that port in the redirect too.

Features, Voice and Moderation settings are per server, picked at the top of the page, and apply without a restart. The moderation values in `.env` (such as `MODERATION_FLAG_THRESHOLD`) are now the defaults a server starts with. The mod-log channel is still one channel for every server.

Before a message reaches Gemini, free checks catch blocked words (through leetspeak and stretched letters), scam links, mass pings and glitch text, and wave through harmless messages like "gg". Gemini reads the channel's last few messages for context and rates severity and certainty from 1 to 10; their product is the score. Deleted messages climb a ladder: a warning DM, then a 10 minute timeout, then 24 hours and a mod alert. Every action gets a case number per server, for `/case`, `/reasoning` and `/history`. All of it is set per server on the Moderation page, along with roles and channels that skip Gemini, and a list of raid bans to undo.

The Rowdiness page ranks members by how often, and how surely, moderation acted on them in the last 30 days, with spam lockouts alongside. It starts empty and fills from the moment this version runs. The Logs page shows the end of `logs/bot.log` and `idiot-voice/logs/idiot-voice.log`.

The bell at the top lists spam lockouts, spent budgets, daily spend over a limit, raid alerts, quarantines and errors in the log. On the Notifications page you can also have Idiot DM you about any of them. For the DMs to arrive, your Discord privacy settings must allow DMs from members of a server you share with him.

Spending has two hard caps, set on the Spending page: a daily cap per server ($1 to start) and a weekly cap across all servers ($4). Once a server reaches its daily cap Idiot stops using Claude there until midnight, and once the week reaches its cap he stops everywhere until Monday. They apply to everyone, you included.

The Servers page lists every server Idiot is in, with totals across all of them. "Add to server" lists the servers you own or can manage that he isn't in yet; Add opens Discord's invite page with that server already picked. The list comes from your last login, so log in again to see servers you've joined since.

## Commands

| Category | Commands |
| --- | --- |
| Voice | `/joincall` `/leavecall` |
| Money | `/balance` `/work` `/beg` `/pay` `/rob` `/crime` `/bank` `/richest` `/ecostatus` |
| Items | `/shop` `/inventory` `/use` `/sell` `/buy` `/listings` `/cancel` |
| Activities | `/hunt` `/dig` `/farm` |
| Factories | `/factory` `/monopoly` `/monopolies` |
| Fishing | `/fish` `/keepnet` `/fishopedia` `/tacklebox` `/showcase` `/trophies` `/fishtop` |
| Houses | `/house` |
| Gambling | `/coinflip` `/slots` `/roulette` `/blackjack` `/scratch` `/horserace` |
| Games | `/minesweeper` `/sokoban` `/memory` `/trivia` `/simon` `/wordle` |
| Investing | `/crypto` `/meme` `/launchpad` |
| Other | `/tutorial` `/pet` `/restaurant` |
| Mods only | `/case` `/reasoning` `/history` `/modlogchannel` `/modstats` `/modsuggestions` `/resethistory` `/lockdown` |

New players can run `/tutorial`: six quick steps (work a shift, play a game, buy a Shovel, dig, put coins in the bank, adopt a pet) that pay 2,600 coins in all and end with pointers to fishing, factories, houses and investing. Steps count when you actually do them, in any order, and each player can only be paid for it once. The first time someone uses the bot, they get a private hint about it.

### Factories

A factory makes crates while you're away. Build a Small one for 7,500 coins with `/factory build`, then pay a crew's wages and supplies and start a 2, 4, 6 or 8 hour shift. Short shifts make fewer, better crates and earn the most per coin spent. Long shifts make more but tire the crew, so their next shift starts worse unless they rest. Factories sometimes break down mid-shift and stop until you `/factory repair` them.

Collect the crates and sell them with one button. The price dips when lots of crates are sold at once and recovers over a couple of hours. Upgrading to Medium or Large takes Scrap Metal, Timber and Leather, which turn up now and then from `/dig`, `/farm` and `/hunt`.

Two players can merge their factories with `/monopoly invite` for a bigger crew, 15% more crates and a steadier price. The crates are split by what each of them paid toward shifts.

As a factory makes more crates over its lifetime it hits milestones, and each one lets you pick one of three modifiers to keep: things like a second forklift, a night shift or a service contract that change output, costs, breakdowns or how the market takes your crates. There are 150 to collect. Equip three with `/factory equip` (a monopoly runs both owners' three) and see your collection with `/factory mods`. You can swap them any time between shifts.

### Fishing

Buy a Fishing Rod in `/shop` and some bait with `/tacklebox buy`, then `/fish` every 10 seconds. Each cast uses one bait. Every catch is a real fish with a random size and weight; rarer and bigger fish sell for more, and about one catch in 10,000 is golden. Some fish only bite in certain seasons, which follow the real calendar (set the server's hemisphere on the dashboard).

You start fishing in Rivers & lakes and on the Coast. More waters open as your Fish O' Pedia grows: Tropical rivers at 25 species, Coral reef at 50, Open ocean at 100 and the Deep sea at 200, each with fish that only live there. Where each fish lives comes from where GBIF's records place it (depth and latitude) and what its Wikipedia article says.

Tackle changes what bites. A line has a hook (Small, Medium, Large or Circle), a bobber (Float, Slip, Sinker, or none) and a bait (Worms, Minnows, Flies, Shrimp, Squid or Lures). Hooks and bobbers are bought once with `/tacklebox buy`; bait comes in packs. Each fish has a best setup, taken from what its Wikipedia article says it eats and where it lives: match all three and it's three times as likely to bite, two and it's half again as likely. `/tacklebox view` shows your line and `/tacklebox equip` changes it.

Now and then a cast brings up a bottle instead of a fish. Some hold a note another player in the server wrote, shown without their name; the rest are empty, with a button to write a note (up to 200 characters, no links or mentions) and toss it back for someone else. Notes go through the server's blocked words and moderation first, anyone can report a found note to the mod log, and each player can have three notes out at once. Notes are gone after 30 days.

Every new species goes in your Fish O' Pedia. `/fishopedia fish:<name>` shows its card once you've caught it, with your personal record weight and its best tackle. Fish you haven't caught yet show which bait they like.

Very rarely a fishing buddy comes up with your catch: Jerry The Fish (1 in 10,000) or Golden Jerry The Fish (1 in 100,000). Once found he stays with you for good. With Jerry, species you haven't caught yet bite twice as often within their rarity; Golden Jerry does that and doubles your golden fish chance too.

Fishing has 50 trophies, from your first catch to the full Fish O' Pedia, each Bronze, Silver, Gold or Platinum. They unlock as you fish (progress from before they existed counts too) and show up on the result that earned them. `/trophies list` shows them all and how close you are, `/trophies pin` puts up to five on your shelf, and `/showcase` (or `/showcase @someone`) shows it off. `/fishtop` ranks the people who fish in your server by species, fish caught, golden fish, heaviest catch or trophies.

Fish names and facts are from Wikipedia (CC BY-SA 4.0), taxonomy from Wikidata (CC0), and habitats, sightings and months from GBIF.org.

### Houses

`/house buy` picks a location, a size and the floor and walls. A small house normally costs 5,000 in the Slums, 12,000 in the Countryside, 15,000 in a Neighborhood, 60,000 in the Luxury District and 200,000 on a Private Island; Medium is 2.5 times that and Large 6 times. You own one at a time. Buying another moves you: the old house sells and your safe, storage and trophy shelf come with you (anything that doesn't fit goes back to your wallet or inventory). `/house sell` sells it outright, and `/house renovate` changes the floors or walls.

Prices move. Each area has a high and a low season on the real (northern) calendar, gets pricier when people buy there and cheaper when they sell, and dips when its rival booms (the Slums against the Private Island, the Neighborhood against the Luxury District; the Countryside only follows the seasons). Everything rises a little when `/work` and factories are paying out more than usual. No area goes below 60% or above 160% of its normal price. `/house market` shows today's prices.

A house's rating (0 to 100) sets what it sells for: 50% of today's price at 0, 70% at 50 and 90% at 100. Materials that suit the area raise it (marble on the island, wood and brick in the countryside) and ones that don't lower it (marble in the slums), a safe smaller than the house lowers it, trophies on the shelf raise it, and unpaid tax drags it down.

Every house has a safe. `/house deposit` and `/house withdraw` move coins in and out, and `/house safe` buys a bigger or tougher one: Small, Medium and Large hold 25,000, 100,000 and 500,000 coins (a safe can't be bigger than the house), and Low, Medium and Maximum security leave a 35%, 20% and 10% chance that `/house rob` gets in. A successful house robbery takes 5 to 25% of the safe. It shares `/rob`'s cooldown and fine, a Crowbar helps, and a pet like the Dragon defends the house the same way it defends your wallet.

Coins won with `/crime` or `/rob` are hot money: `/bank deposit` won't take them. Spending uses hot coins first, paying someone hands the hot part on with it, and the safe keeps track of what's hot, so the only way to get rid of it is to spend it. A house safe is the place to keep it in the meantime.

`/house store` and `/house take` keep items in the house (5, 10 or 20 different items by house size), and `/house shelf` puts up to 10 of your fishing trophies on display. `/house stats` (or `/house stats @someone`) shows the value, rating, sale price, tax, safe, storage and shelf. Pets whose owner has a house get bored half again as slowly.

`/house upgrade` adds rooms. An Aquarium (10,000) puts an **Add to aquarium** button on every `/fish` catch and holds 5 fish; `/house aquarium` shows the tank and puts fish back in your keepnet. Rarer fish raise the house rating, and selling the house loses them for good. A kitchen (Small 5,000, Medium 15,000, Central 40,000, no bigger than the house) lets you cook what you hunt instead of selling it: a Small kitchen fits rabbits and turkeys, a Medium one deer and boar too, and a Central one bears and the Golden Stag. Eating cuts your /work, /beg, /crime, /hunt, /dig and /farm cooldowns by 10% (rabbit) up to 40% (Golden Stag) for one to four hours. A kitchen the size of the house raises the rating and a smaller one lowers it.

A Greenhouse (25,000) brings `/farm` round every 20 minutes instead of 30, halves the pest-ridden plots and pays 40% more; a Toolshed (20,000) halves the dirt on `/dig` and pays 50% more. A Mine (30,000) lets you dig under the house with `/house mine` once an hour: each dig goes a meter deeper and turns up something old (bottles and musket balls near the top, Roman coins and WWII helmets lower down, fossils, a knight's sword or a dinosaur skull at 30 m), but every meter of hole costs 2 rating, up to 40, until you pay 2,000 a meter to fill it in. A Factory workbench (15,000) fixes your factory the moment it breaks down, for 25% less than a normal repair. The Robot Maid (250,000) works 12 hours and charges for 12, splitting her shift between up to three chores you set with `/house maid`: guarding the safe (robberies 10 points less likely), looking after your pet, paying unpaid property tax, or tending the greenhouse or sharpening the tools (20% more from `/farm` or `/dig` while she's on it). Each of these upgrades raises the house rating, the maid most of all, and all of them move with you.

`/house sleep` puts you to bed for 10 minutes, during which only `/house` commands work. Sleep the whole way and you're Rested for an hour: /hunt, /dig and /farm pay 25% more. `/house wake` gets you up early without the bonus. You can sleep once every 6 hours.

Houses pay 0.5% of their price in property tax every day, taken from the safe first and then your wallet. Tax that can't be paid becomes house debt and locks the house (no deposits, storage, new safes or moving) until `/house paytax` clears it.

## How it works

Two programs share one bot account:

- **`idiot/`** (Python) handles chat, commands, moderation, and all the thinking.
- **`idiot-voice/`** (Node.js) holds the call connection, because Discord calls need DAVE encryption and discord.py doesn't support it.

They pass audio to each other through Redis, which also stores the economy. Speech is transcribed locally with NVIDIA Parakeet (English only) and spoken with Edge TTS.

```
idiot/
  chat/         replies, images, links, spending limits
  voice/        wake phrase, speech in and out
  moderation/   message scoring and mod commands
  features/     economy, games, gambling, pets, and the rest
  prompt.py     the bot's personality
idiot-voice/    Discord voice connection
```

## Good to know

- Moderation sends your server's messages to Google's Gemini API. Leave `GEMINI_API_KEY` blank to turn it off.
- Voice always connects to Redis at `localhost:6379`.

## License

[AGPL-3.0](LICENSE). If you run a modified version for other people, you have to share your source code with them.
