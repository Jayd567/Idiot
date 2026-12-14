import type { Redis } from "ioredis";

// Written by the Python dashboard: one hash per server, each value JSON.
export async function voiceEnabled(redis: Redis, guildId: string): Promise<boolean> {
  try {
    const raw = await redis.hget(`dashboard:settings:${guildId}`, "voice_enabled");
    return raw === null || JSON.parse(raw) !== false;
  } catch {
    // Redis down or a mangled value: fall back to the default, which is on.
    return true;
  }
}
