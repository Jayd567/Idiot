/**
 * Wire format shared (conceptually) with the Python side's redis worker.
 * Redis pub/sub messages here are raw Buffers, framed as:
 *
 *   [4 bytes: uint32 LE header length] [header JSON bytes] [binary payload]
 *
 * The header carries everything structured (guild/user ids, sample rate,
 * event type, etc); the payload is raw bytes (PCM audio in, PCM/MP3 audio
 * out) or empty for pure events. Framing it this way (rather than two
 * separate channels) keeps a header always attached to its exact audio
 * chunk with no reassembly/ordering ambiguity across channels.
 *
 * Channel naming (per-guild, since the Python bot only runs one call per
 * guild at a time, same assumption /joincall already makes):
 *   voice:{guildId}:in       -- mic audio, TS -> Python (per speaker)
 *   voice:{guildId}:events   -- join/leave/mute/speaking events, TS -> Python
 *   voice:{guildId}:out      -- synthesized reply audio, Python -> TS
 *   voice:{guildId}:control  -- control messages, Python -> TS (e.g. "leave")
 */

export interface InAudioHeader {
  type: "audio_in";
  guildId: string;
  userId: string;
  displayName: string;
  sampleRate: number; // 48000
  channels: number; // 2 (discord.js voice receive is stereo)
  sampleWidth: number; // 2 (16-bit PCM)
  timestampMs: number;
}

export type VoiceEvent =
  | { type: "user_joined"; guildId: string; userId: string; displayName: string }
  | { type: "user_left"; guildId: string; userId: string; displayName: string }
  | { type: "mute_changed"; guildId: string; userId: string; displayName: string; muted: boolean }
  | { type: "deaf_changed"; guildId: string; userId: string; displayName: string; deafened: boolean }
  | { type: "bot_joined"; guildId: string; channelId: string }
  | { type: "bot_left"; guildId: string };

export interface OutAudioHeader {
  type: "audio_out";
  guildId: string;
  format: "pcm_s16le" | "mp3";
  sampleRate: number;
  channels: number;
}

export type ControlMessage =
  | { type: "leave"; guildId: string };

export function encodeFrame(header: object, payload: Buffer = Buffer.alloc(0)): Buffer {
  const headerBuf = Buffer.from(JSON.stringify(header), "utf8");
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32LE(headerBuf.length, 0);
  return Buffer.concat([lenBuf, headerBuf, payload]);
}

export function decodeFrame(buf: Buffer): { header: any; payload: Buffer } {
  const headerLen = buf.readUInt32LE(0);
  const header = JSON.parse(buf.subarray(4, 4 + headerLen).toString("utf8"));
  const payload = buf.subarray(4 + headerLen);
  return { header, payload };
}
