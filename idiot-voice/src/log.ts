/**
 * Tees all console output to a log file (in addition to the terminal),
 * and catches process-level crashes that would otherwise just vanish
 * when the window closes. Import this FIRST, before anything else, so
 * every subsequent console.log/warn/error call anywhere in the process
 * gets captured -- no need to change any existing call site.
 *
 * Log file: idiot-voice/logs/idiot-voice.log (created next to this
 * project, not wherever the process happens to be run from -- so it's
 * always in the same place regardless of cwd).
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { inspect } from "node:util";

const PROJECT_ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const LOG_DIR = path.join(PROJECT_ROOT, "logs");
fs.mkdirSync(LOG_DIR, { recursive: true });
export const LOG_FILE_PATH = path.join(LOG_DIR, "idiot-voice.log");

const logStream = fs.createWriteStream(LOG_FILE_PATH, { flags: "a" });

function formatArgs(args: unknown[]): string {
  return args
    .map((a) => (typeof a === "string" ? a : inspect(a, { depth: 4 })))
    .join(" ");
}

function writeLine(level: string, args: unknown[]): void {
  const line = `[${new Date().toISOString()}] [${level}] ${formatArgs(args)}\n`;
  logStream.write(line);
}

function tee(level: string, original: (...args: unknown[]) => void) {
  return (...args: unknown[]) => {
    original(...args);
    writeLine(level, args);
  };
}

console.log = tee("LOG", console.log.bind(console));
console.warn = tee("WARN", console.warn.bind(console));
console.error = tee("ERROR", console.error.bind(console));

// These are what actually matter for "it crashed and I don't know why" --
// an uncaught exception or rejected promise with nothing awaiting it
// normally just prints to stderr and the process dies; a closed terminal
// window loses that instantly. Captured here so it's always in the log
// file, full stack trace included, even after the window's gone.
process.on("uncaughtException", (err) => {
  writeLine("FATAL", [`Uncaught exception: ${err?.stack || err}`]);
  console.error("[fatal] Uncaught exception (see logs/idiot-voice.log):", err);
});
process.on("unhandledRejection", (reason) => {
  const detail = reason instanceof Error ? reason.stack || reason.message : String(reason);
  writeLine("FATAL", [`Unhandled promise rejection: ${detail}`]);
  console.error("[fatal] Unhandled promise rejection (see logs/idiot-voice.log):", reason);
});

writeLine("LOG", ["--- process started ---"]);
