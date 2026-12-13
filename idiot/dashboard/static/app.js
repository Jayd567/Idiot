"use strict";

const REFRESH_MS = 5000;
const GUILD_STORAGE_KEY = "idiot.guild";

const $ = (id) => document.getElementById(id);

let csrf = "";
let guildId = null;

class LoggedOut extends Error {}

async function getJSON(url) {
  const resp = await fetch(url);
  if (resp.status === 401) {
    location.href = "/login";
    throw new LoggedOut();
  }
  if (!resp.ok) throw new Error(`${url} returned ${resp.status}`);
  return resp.json();
}

function setImage(img, url) {
  img.hidden = !url;
  if (url) img.src = url;
}

function setState(name, kind, text) {
  $(`${name}-dot`).className = `dot ${kind}`;
  $(`${name}-state`).textContent = text;
}

function formatDuration(seconds) {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m`;
  return `${Math.floor(seconds)}s`;
}

// Top bar

function showGuilds(guilds) {
  const select = $("guild-select");
  select.replaceChildren(...guilds.map((g) => new Option(g.name, g.id)));
  if (!guilds.length) {
    select.append(new Option("No servers", ""));
    select.disabled = true;
    return;
  }

  const saved = localStorage.getItem(GUILD_STORAGE_KEY);
  guildId = guilds.some((g) => g.id === saved) ? saved : guilds[0].id;
  select.value = guildId;

  const showIcon = () => setImage($("guild-icon"), guilds.find((g) => g.id === guildId).icon_url);
  showIcon();
  select.addEventListener("change", () => {
    guildId = select.value;
    localStorage.setItem(GUILD_STORAGE_KEY, guildId);
    showIcon();
    refresh();
  });
}

async function loadMe() {
  const me = await getJSON("/api/me");
  csrf = me.csrf;
  setImage($("bot-avatar"), me.bot.avatar_url);
  setImage($("user-avatar"), me.user.avatar_url);
  $("user-name").textContent = me.user.name;
  showGuilds(me.guilds);
}

function setUpUserMenu() {
  const button = $("user-button");
  const menu = $("user-menu");
  const setOpen = (open) => {
    menu.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
  };

  button.addEventListener("click", (event) => {
    event.stopPropagation();
    setOpen(menu.hidden);
  });
  document.addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setOpen(false);
  });

  $("logout").addEventListener("click", async () => {
    await fetch("/logout", { method: "POST", headers: { "X-CSRF-Token": csrf } });
    location.href = "/login";
  });
}

// Overview

function showStatus(status) {
  const bot = status.bot;
  setState("bot", bot.online ? "good" : "bad", bot.online ? "Online" : "Offline");
  const latency = bot.latency_ms === null ? "-" : bot.latency_ms;
  $("bot-detail").textContent = `${latency} ms · ${bot.servers} ${bot.servers === 1 ? "server" : "servers"}`;
  $("bot-uptime").textContent = `Up ${formatDuration(bot.uptime_seconds)}`;

  setState("redis", status.redis.online ? "good" : "bad", status.redis.online ? "Online" : "Offline");

  const bridge = status.voice_bridge;
  const bridgeKinds = { running: "good", stopped: "bad", unknown: "" };
  const bridgeLabels = { running: "Running", stopped: "Stopped", unknown: "Unknown" };
  setState("bridge", bridgeKinds[bridge.state], bridgeLabels[bridge.state]);
  if (bridge.state === "unknown") {
    $("bridge-detail").textContent = "Needs Redis to check";
  } else if (bridge.last_seen_seconds === null) {
    $("bridge-detail").textContent = "Never seen";
  } else {
    $("bridge-detail").textContent = `Last seen ${formatDuration(bridge.last_seen_seconds)} ago`;
  }
  $("call-detail").textContent = status.call ? `In call: ${status.call.channel}` : "Not in a call";

  showProblems(status.problems);
}

function showProblems(problems) {
  const rows = problems.map((p) => {
    const row = document.createElement("li");
    const cells = [
      ["time", p.time.slice(11)],
      [`level level-${p.level.toLowerCase()}`, p.level],
      ["source", p.source],
      ["message", p.message],
    ];
    for (const [className, text] of cells) {
      const cell = document.createElement("span");
      cell.className = className;
      cell.textContent = text;
      row.append(cell);
    }
    return row;
  });
  $("problems").replaceChildren(...rows);
  $("no-problems").hidden = problems.length > 0;
}

// Polling

let timer = null;

async function refresh() {
  clearTimeout(timer);
  try {
    const query = guildId ? `?guild=${encodeURIComponent(guildId)}` : "";
    showStatus(await getJSON(`/api/status${query}`));
    $("offline-bar").hidden = true;
  } catch (err) {
    if (err instanceof LoggedOut) return;
    $("offline-bar").hidden = false;
  }
  timer = setTimeout(refresh, REFRESH_MS);
}

async function main() {
  setUpUserMenu();
  try {
    await loadMe();
  } catch (err) {
    if (err instanceof LoggedOut) return;
    $("offline-bar").hidden = false;
  }
  refresh();
}

main();
