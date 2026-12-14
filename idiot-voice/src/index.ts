import "./log.js"; // must be first: tees all console output to logs/idiot-voice.log
import "dotenv/config";
import {
  Client,
  GatewayIntentBits,
  SlashCommandBuilder,
  REST,
  Routes,
  ChannelType,
  type VoiceBasedChannel,
} from "discord.js";
import {
  joinVoiceChannel,
  createAudioPlayer,
  createAudioResource,
  StreamType,
  AudioPlayerStatus,
  VoiceConnectionStatus,
  EndBehaviorType,
  type VoiceConnection,
} from "@discordjs/voice";
import OpusScript from "opusscript";
import { PassThrough } from "node:stream";
import { Redis } from "ioredis";
import { RedisBridge } from "./redisBridge.js";
import { startHeartbeat } from "./heartbeat.js";
import { voiceEnabled } from "./settings.js";
import type { InAudioHeader } from "./protocol.js";

// .trim() matters here: a stray trailing \r (common when a .env gets
// created via a Windows tool that doesn't do plain LF) or leading
// whitespace makes an otherwise-correct token fail Discord's format
// check, which surfaces as an opaque "TokenInvalid" from deep inside
// discord.js with no hint that the token string itself was the problem.
const DISCORD_TOKEN = (process.env.DISCORD_TOKEN || "").trim();
const DEV_GUILD_ID = (process.env.DEV_GUILD_ID || "").trim() || undefined;
const REDIS_URL = process.env.REDIS_URL || "redis://localhost:6379";

// For reading dashboard settings. Gives up within a second so /joincall isn't held up by a dead Redis.
const settingsRedis = new Redis(REDIS_URL, { maxRetriesPerRequest: 1, commandTimeout: 1000 });
settingsRedis.on("error", () => {});

if (!DISCORD_TOKEN || DISCORD_TOKEN === "paste_your_existing_bot_token_here") {
  throw new Error("DISCORD_TOKEN is not set in .env (or still has the placeholder text in it)");
}
// Never log the token itself. A real Discord bot token always has this
// three-segment, dot-separated shape; logging just the shape (not the
// value) confirms at a glance whether what got loaded is even in the
// right ballpark, without printing a secret to the console.
console.log(
  `[env] DISCORD_TOKEN loaded (${DISCORD_TOKEN.length} chars, ` +
    `${DISCORD_TOKEN.split(".").length} segment(s) split on '.', expect 3)`,
);
if (!DEV_GUILD_ID) {
  console.warn("[env] DEV_GUILD_ID is not set -- command registration will fail until it is.");
}

// One active session per guild, mirroring the Python bot's own
// "one /joincall at a time per server" assumption.
interface GuildSession {
  connection: VoiceConnection;
  bridge: RedisBridge;
  channel: VoiceBasedChannel;
  player: ReturnType<typeof createAudioPlayer>;
  // userId -> in-progress opus decoder stream, torn down when they stop
  // speaking (discord.js voice fires a fresh 'start' per utterance).
  activeDecoders: Set<string>;
}

const sessions = new Map<string, GuildSession>();

const client = new Client({
  intents: [
    GatewayIntentBits.Guilds,
    GatewayIntentBits.GuildVoiceStates,
  ],
});

// Renamed from joincall2/leavecall2: this Redis-bridged, DAVE-capable
// path is now THE /joincall and /leavecall, not an experimental
// alternative to a separate Python-native one. bot.py's own
// `joincall`/`leavecall` functions still exist (kept for their
// Stage-channel support, which this Node path doesn't have) but are
// deliberately left unregistered as slash commands -- see the comment
// above them in bot.py -- so there's no name collision.
const commands = [
  new SlashCommandBuilder()
    .setName("joincall")
    .setDescription("Idiot joins a voice channel and listens for 'hey idiot'")
    .addChannelOption((opt) =>
      opt
        .setName("channel")
        .setDescription("Voice channel to join")
        .addChannelTypes(ChannelType.GuildVoice)
        .setRequired(true),
    ),
  new SlashCommandBuilder()
    .setName("leavecall")
    .setDescription("Idiot leaves the voice channel"),
].map((c) => c.toJSON());

async function registerCommands(): Promise<void> {
  // This bot user's command lists (both the global one and each guild's
  // copy of it) are already owned by the existing Python process --
  // bot.py's on_ready does tree.copy_global_to(guild) + tree.sync(guild=...)
  // on every startup. Both Routes.applicationCommands (global) AND
  // Routes.applicationGuildCommands (per-guild) are REST PUTs that fully
  // REPLACE that whole list, not merge into it -- calling either one from
  // here would delete /modlogchannel, /resethistory, etc. the moment
  // either process next restarts. So this only ever creates/recreates
  // THIS process's own two commands individually, which is additive and
  // can't touch anything Python registered.
  if (!DEV_GUILD_ID) {
    throw new Error(
      "DEV_GUILD_ID is not set in .env. Set it to your server's id " +
        "(right-click the server icon in Discord with Developer Mode on -> " +
        "Copy Server ID) so these commands register instantly instead of " +
        "waiting on global propagation.",
    );
  }
  const rest = new REST({ version: "10" }).setToken(DISCORD_TOKEN);
  const appId = client.user!.id;

  const existing = (await rest.get(
    Routes.applicationGuildCommands(appId, DEV_GUILD_ID),
  )) as { id: string; name: string }[];
  const existingById = new Map(existing.map((c) => [c.name, c.id]));

  for (const cmd of commands) {
    const existingId = existingById.get(cmd.name);
    if (existingId) {
      // These two names USED TO belong to bot.py's own Python-native
      // /joincall and /leavecall (before that side stopped registering
      // them in favor of this bridge). A plain "already registered,
      // skip" check here would leave whatever stale definition is
      // already sitting there -- possibly still the old Python schema,
      // if this process happens to start before bot.py's next restart
      // gets a chance to drop it -- so this process's own two commands
      // always delete-then-recreate by name by name, guaranteeing this
      // side's schema wins regardless of what was there before or which
      // process started first.
      await rest.delete(Routes.applicationGuildCommand(appId, DEV_GUILD_ID, existingId));
      await rest.post(Routes.applicationGuildCommands(appId, DEV_GUILD_ID), { body: cmd });
      console.log(`[commands] Replaced '${cmd.name}' in guild ${DEV_GUILD_ID} (was id ${existingId})`);
      continue;
    }
    await rest.post(Routes.applicationGuildCommands(appId, DEV_GUILD_ID), { body: cmd });
    console.log(`[commands] Created '${cmd.name}' in guild ${DEV_GUILD_ID}`);
  }
}

async function joinCall(guildId: string, channel: VoiceBasedChannel): Promise<void> {
  if (sessions.has(guildId)) {
    throw new Error("Already in a call in this server (use /leavecall first).");
  }

  const connection = joinVoiceChannel({
    channelId: channel.id,
    guildId,
    adapterCreator: channel.guild.voiceAdapterCreator,
    selfDeaf: false, // must hear to receive audio
    selfMute: false,
  });

  const bridge = new RedisBridge(REDIS_URL, guildId);
  await bridge.connect();

  const player = createAudioPlayer();
  connection.subscribe(player);

  const session: GuildSession = { connection, bridge, channel, player, activeDecoders: new Set() };
  sessions.set(guildId, session);

  connection.on(VoiceConnectionStatus.Ready, () => {
    console.log(`[voice] Connection ready in guild ${guildId}`);
    bridge.publishEvent({ type: "bot_joined", guildId, channelId: channel.id });
  });

  connection.on(VoiceConnectionStatus.Disconnected, async () => {
    console.log(`[voice] Disconnected in guild ${guildId}, tearing down session`);
    await teardownSession(guildId);
  });

  // --- Receiving: subscribe to every speaking-start event and decode
  // that user's Opus packets into raw PCM, forwarded to Redis per-chunk.
  // This is the DAVE-decrypted audio -- @discordjs/voice (via
  // @snazzah/davey) already handles the E2E decrypt before handing us
  // anything here, which is the whole reason for this TS process
  // existing.
  //
  // Decoding is done by hand (raw opusscript calls) instead of piping
  // through prism-media's opus.Decoder Transform: Discord's receive
  // stream includes the occasional non-Opus packet (short silence/DTX
  // marker frames a few bytes long, and real-world packet loss/corruption
  // regardless of DAVE), and prism-media's Decoder treats ANY bad packet
  // as fatal -- it destroys the whole Transform stream, which is exactly
  // what was happening here (one bad packet from a real speaker and the
  // whole capture died silently, with nothing ever reaching Redis). This
  // mirrors the same fix already made on the Python side for the same
  // class of bug (see _resilient_pop_data in bot.py): catch a decode
  // failure per-packet, drop just that one frame, and keep going --
  // Opus decoding is stateful (each frame predicts from the last), so a
  // fresh decoder instance is created after a failure rather than reusing
  // a now-desynced one.
  const receiver = connection.receiver;
  receiver.speaking.on("start", (userId) => {
    if (session.activeDecoders.has(userId)) return;
    session.activeDecoders.add(userId);

    const member = channel.guild.members.cache.get(userId);
    const displayName = member?.displayName ?? userId;

    const opusStream = receiver.subscribe(userId, {
      end: { behavior: EndBehaviorType.AfterSilence, duration: 700 },
    });

    let decoder = new OpusScript(48000, 2, OpusScript.Application.AUDIO);

    const publishPcm = (pcmChunk: Buffer) => {
      const header: InAudioHeader = {
        type: "audio_in",
        guildId,
        userId,
        displayName,
        sampleRate: 48000,
        channels: 2,
        sampleWidth: 2,
        timestampMs: Date.now(),
      };
      bridge.publishAudioIn(header, pcmChunk);
    };

    let packetCount = 0;
    let failCount = 0;
    opusStream.on("data", (packet: Buffer) => {
      // Discord sends a short (<=3 byte) marker frame as a "stopped
      // talking" / comfort-noise indicator -- not a real Opus frame at
      // all, so don't even try to decode it.
      if (packet.length <= 3) return;
      packetCount++;
      try {
        const pcm = decoder.decode(packet);
        publishPcm(pcm);
        if (packetCount <= 5) {
          // TEMPORARY diagnostic: confirm what a SUCCESSFUL decode's raw
          // bytes look like, to compare against failures below. Remove
          // once receive is confirmed working end to end.
          console.log(
            `[voice-diag] OK #${packetCount} from ${displayName}: len=${packet.length} first8=${packet.subarray(0, 8).toString("hex")}`,
          );
        }
      } catch (err) {
        failCount++;
        if (failCount <= 8) {
          // TEMPORARY diagnostic -- see above.
          console.log(
            `[voice-diag] FAIL #${failCount} from ${displayName}: len=${packet.length} first8=${packet.subarray(0, 8).toString("hex")} err=${(err as Error).message}`,
          );
        }
        console.warn(
          `[voice] Skipped an unreadable Opus packet from ${displayName} (${(err as Error).message}); resetting decoder`,
        );
        try {
          decoder.delete();
        } catch {
          // best-effort cleanup of the old WASM instance
        }
        decoder = new OpusScript(48000, 2, OpusScript.Application.AUDIO);
      }
    });

    const cleanup = () => {
      session.activeDecoders.delete(userId);
      try {
        decoder.delete();
      } catch {
        // already gone / never fully initialized -- fine
      }
    };
    opusStream.once("end", cleanup);
    opusStream.once("error", (err) => {
      console.error(`[voice] Opus receive stream error for ${displayName}:`, err);
      cleanup();
    });
  });

  // --- Sending: Python publishes synthesized reply audio (raw PCM s16le,
  // 48kHz stereo -- have the Python side resample edge-tts's output to
  // this instead of doing it here) to voice:{guildId}:out, we wrap it in
  // a fresh PassThrough + audio resource per message and play it.
  bridge.onOutAudio((header, payload) => {
    if (header.format !== "pcm_s16le") {
      console.warn(`[voice] Unsupported out-audio format: ${header.format}`);
      return;
    }
    const pass = new PassThrough();
    pass.end(payload);
    const resource = createAudioResource(pass, { inputType: StreamType.Raw });
    session.player.play(resource);
  });

  bridge.onControl((msg) => {
    if (msg.type === "leave") {
      teardownSession(guildId).catch((e) => console.error("[voice] teardown error:", e));
    }
  });

  session.player.on(AudioPlayerStatus.Idle, () => {
    // Nothing queued right now -- normal idle between replies, not an error.
  });
}

async function teardownSession(guildId: string): Promise<void> {
  const session = sessions.get(guildId);
  if (!session) return;
  sessions.delete(guildId);
  try {
    session.bridge.publishEvent({ type: "bot_left", guildId });
  } catch {
    // best-effort
  }
  await session.bridge.close();
  session.connection.destroy();
}

client.once("ready", async () => {
  console.log(`[ready] Logged in as ${client.user?.tag}`);
  startHeartbeat(REDIS_URL);
  await registerCommands();
});

client.on("interactionCreate", async (interaction) => {
  if (!interaction.isChatInputCommand()) return;
  if (!interaction.guildId) {
    await interaction.reply({ content: "Server only.", ephemeral: true });
    return;
  }

  if (interaction.commandName === "joincall") {
    if (!(await voiceEnabled(settingsRedis, interaction.guildId))) {
      await interaction.reply({ content: "Voice is turned off on this server.", ephemeral: true });
      return;
    }
    const channel = interaction.options.getChannel("channel", true) as VoiceBasedChannel;
    await interaction.deferReply();
    try {
      await joinCall(interaction.guildId, channel);
      await interaction.editReply(`Joined **${channel.name}**.`);
    } catch (err: any) {
      // The Discord reply only ever shows err.message (often a one-liner
      // like an ioredis timeout message that doesn't say much on its
      // own) -- the full error INCLUDING stack trace always goes to
      // logs/idiot-voice.log via the console.error tee in log.ts, so
      // that's the thing to grab when this happens.
      console.error("[voice] Failed to join call:", err);
      await interaction.editReply(
        `Couldn't join: ${err.message}\n(full details in idiot-voice/logs/idiot-voice.log)`,
      );
    }
  }

  if (interaction.commandName === "leavecall") {
    if (!sessions.has(interaction.guildId)) {
      await interaction.reply({ content: "Not in a call.", ephemeral: true });
      return;
    }
    await teardownSession(interaction.guildId);
    await interaction.reply("Left the call.");
  }
});

client.login(DISCORD_TOKEN);
