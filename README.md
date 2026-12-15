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
| Gambling | `/coinflip` `/slots` `/roulette` `/blackjack` `/scratch` `/horserace` |
| Games | `/minesweeper` `/sokoban` `/memory` `/trivia` `/simon` `/wordle` |
| Investing | `/crypto` `/meme` `/launchpad` |
| Other | `/pet` `/restaurant` |
| Mods only | `/case` `/reasoning` `/history` `/modlogchannel` `/modstats` `/modsuggestions` `/resethistory` `/lockdown` |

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
