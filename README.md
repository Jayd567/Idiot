# Idiot

A Discord bot that roasts your server, joins your calls, runs a fake economy, and moderates chat. Replies are powered by Claude.

- **Chat:** mention the bot and it answers. It can read images, GIFs, links, and voice messages.
- **Voice:** `/joincall`, then say "hey idiot".
- **Economy:** jobs, crime, gambling, minigames, pets, and fake crypto.
- **Moderation:** scores messages with Gemini, then deletes or flags the bad ones (optional).

## Quick start

You need Python 3.10+, Node.js 22.12+, FFmpeg, Redis, and Git. In the [Discord developer portal](https://discord.com/developers/applications), turn on the **Message Content** intent for your bot.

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
| `WHISPER_DEVICE` | `.env` | No | Defaults to `cuda`, and falls back to CPU |

More settings live in `idiot/config.py` and each feature's `config.py`.

## Commands

| Category | Commands |
| --- | --- |
| Voice | `/joincall` `/leavecall` |
| Money | `/balance` `/work` `/beg` `/pay` `/rob` `/crime` `/bank` `/richest` `/ecostatus` |
| Items | `/shop` `/inventory` `/use` `/sell` `/buy` `/listings` `/cancel` |
| Activities | `/hunt` `/dig` `/farm` |
| Gambling | `/coinflip` `/slots` `/roulette` `/blackjack` `/scratch` `/horserace` |
| Games | `/minesweeper` `/sokoban` `/memory` `/trivia` `/simon` `/wordle` |
| Investing | `/crypto` `/meme` `/launchpad` |
| Other | `/pet` `/restaurant` |
| Mods only | `/modlogchannel` `/modstats` `/modsuggestions` `/resethistory` `/lockdown` |

## How it works

Two programs share one bot account:

- **`idiot/`** (Python) handles chat, commands, moderation, and all the thinking.
- **`idiot-voice/`** (Node.js) holds the call connection, because Discord calls need DAVE encryption and discord.py doesn't support it.

They pass audio to each other through Redis, which also stores the economy. Speech is transcribed locally with Whisper and spoken with Edge TTS.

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
