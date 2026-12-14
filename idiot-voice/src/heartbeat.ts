import { Redis } from "ioredis";

// The Python dashboard reads this key to tell whether idiot-voice is running.
const HEARTBEAT_KEY = "idiot-voice:heartbeat";
const INTERVAL_MS = 10_000;
const EXPIRE_SECONDS = 30;
const ERROR_LOG_EVERY_MS = 60_000;

export function startHeartbeat(redisUrl: string): void {
  const redis = new Redis(redisUrl, { maxRetriesPerRequest: 1 });
  let lastErrorLog = 0;

  // ioredis also emits connection errors as events; without a listener they crash the process.
  redis.on("error", () => {});

  const beat = async () => {
    try {
      await redis.set(HEARTBEAT_KEY, String(Date.now()), "EX", EXPIRE_SECONDS);
    } catch (err) {
      if (Date.now() - lastErrorLog >= ERROR_LOG_EVERY_MS) {
        lastErrorLog = Date.now();
        console.warn(`[heartbeat] Couldn't write to Redis: ${err}`);
      }
    }
  };

  void beat();
  setInterval(beat, INTERVAL_MS);
}
