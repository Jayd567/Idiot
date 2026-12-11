import { Redis } from "ioredis";
import { encodeFrame, decodeFrame, type VoiceEvent, type ControlMessage } from "./protocol.js";

/**
 * Thin wrapper around two ioredis connections (ioredis requires a
 * dedicated connection for subscribing -- it can't publish and subscribe
 * on the same connection instance) with the buffer-mode helpers wired up,
 * since audio payloads are binary, not strings.
 */
export class RedisBridge {
  private pub: Redis;
  private sub: Redis;
  private controlHandlers: ((msg: ControlMessage) => void)[] = [];
  private outAudioHandlers: ((header: any, payload: Buffer) => void)[] = [];

  constructor(redisUrl: string, private guildId: string) {
    this.pub = new Redis(redisUrl);
    this.sub = new Redis(redisUrl);
  }

  async connect(): Promise<void> {
    // ioredis connects lazily on first command by default, but subscribe
    // needs the buffer-aware listener wired before messages can arrive.
    // ioredis delivers pub/sub payloads as Buffers via the 'messageBuffer'
    // event regardless of which subscribe() variant is called -- there's
    // no separate "subscribeBuffer" method, just this listener choice.
    await this.sub.subscribe(
      `voice:${this.guildId}:out`,
      `voice:${this.guildId}:control`,
    );
    this.sub.on("messageBuffer", (channel: Buffer, message: Buffer) => {
      const ch = channel.toString("utf8");
      const { header, payload } = decodeFrame(message);
      if (ch === `voice:${this.guildId}:out`) {
        for (const h of this.outAudioHandlers) h(header, payload);
      } else if (ch === `voice:${this.guildId}:control`) {
        for (const h of this.controlHandlers) h(header as ControlMessage);
      }
    });
  }

  publishAudioIn(header: object, pcm: Buffer): void {
    this.pub.publish(`voice:${this.guildId}:in`, encodeFrame(header, pcm));
  }

  publishEvent(event: VoiceEvent): void {
    this.pub.publish(`voice:${this.guildId}:events`, encodeFrame(event));
  }

  onOutAudio(handler: (header: any, payload: Buffer) => void): void {
    this.outAudioHandlers.push(handler);
  }

  onControl(handler: (msg: ControlMessage) => void): void {
    this.controlHandlers.push(handler);
  }

  async close(): Promise<void> {
    await this.sub.quit();
    await this.pub.quit();
  }
}
