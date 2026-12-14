"use strict";

const REFRESH_MS = 5000;
const GUILD_STORAGE_KEY = "idiot.guild";
const VIEWS = ["overview", "servers", "spending", "features", "voice", "moderation", "rowdiness", "logs", "notifications"];

const $ = (id) => document.getElementById(id);

let csrf = "";
let guildId = null;
let guilds = [];

class LoggedOut extends Error {}

function checkLoggedIn(resp) {
  if (resp.status === 401) {
    location.href = "/login";
    throw new LoggedOut();
  }
}

async function getJSON(url) {
  const resp = await fetch(url);
  checkLoggedIn(resp);
  if (!resp.ok) throw new Error(`${url} returned ${resp.status}`);
  return resp.json();
}

async function postJSON(url, body) {
  let resp;
  try {
    resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body),
    });
  } catch {
    // Callers treat this like any failed save, so nothing is left half-done.
    return { ok: false, data: { error: "Can't reach the bot" } };
  }
  checkLoggedIn(resp);
  const data = await resp.json().catch(() => ({}));
  refresh();
  return { ok: resp.ok, data };
}

function setImage(img, url) {
  img.hidden = !url;
  if (url) img.src = url;
}

function setState(name, kind, text) {
  $(`${name}-dot`).className = `dot ${kind}`;
  $(`${name}-state`).textContent = text;
}

// Top bar

// Called again when Idiot joins or leaves a server, so it keeps the current pick if it can.
function showGuilds(list) {
  guilds = list;
  const select = $("guild-select");
  select.replaceChildren(...guilds.map((g) => new Option(g.name, g.id)));
  select.disabled = !guilds.length;
  if (!guilds.length) {
    select.append(new Option("No servers", ""));
    guildId = null;
    setImage($("guild-icon"), null);
    return;
  }

  const wanted = guildId ?? localStorage.getItem(GUILD_STORAGE_KEY);
  pickGuild(guilds.some((g) => g.id === wanted) ? wanted : guilds[0].id);
}

function pickGuild(id) {
  guildId = id;
  $("guild-select").value = id;
  localStorage.setItem(GUILD_STORAGE_KEY, id);
  setImage($("guild-icon"), guilds.find((g) => g.id === id)?.icon_url);
}

function setUpPicker() {
  $("guild-select").addEventListener("change", (event) => {
    pickGuild(event.target.value);
    refresh();
  });
}

async function loadMe() {
  const me = await getJSON("/api/me");
  csrf = me.csrf;
  setImage($("bot-avatar"), me.bot.avatar_url);
  $("favicon").href = me.bot.avatar_url;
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

// Views

function currentView() {
  const name = location.hash.slice(1);
  return VIEWS.includes(name) ? name : "overview";
}

function showView() {
  const view = currentView();
  for (const name of VIEWS) $(`view-${name}`).hidden = name !== view;
  for (const link of document.querySelectorAll(".nav-item")) {
    const active = link.dataset.view === view;
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  refresh();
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

function guildQuery() {
  return guildId ? `?guild=${encodeURIComponent(guildId)}` : "";
}

async function refreshOverview() {
  const perServer = (path) => (guildId ? getJSON(path + guildQuery()) : Promise.reject(new Error("no server")));
  const [status, spending, guildSettings, modStats] = await Promise.allSettled([
    getJSON(`/api/status${guildQuery()}`),
    getJSON("/api/spending"),
    perServer("/api/guild-settings"),
    perServer("/api/moderation/stats"),
  ]);
  if (spending.status === "fulfilled") {
    $("overview-spend").textContent = formatMoney(spending.value.today);
    $("overview-spend-note").hidden = !spending.value.redis_offline;
    $("overview-lockouts").textContent = spending.value.lockouts.length;
  }
  if (guildSettings.status === "fulfilled") {
    const off = GuildSettings.turnedOff(guildSettings.value.settings);
    $("overview-off").textContent = off.length ? off.join(", ") : "Nothing";
  }
  if (modStats.status === "fulfilled") {
    const flags = Moderation.flagsToday(modStats.value);
    $("overview-flags").textContent = flags === null ? "-" : flags;
    $("overview-flags-note").hidden = flags !== null;
  }
  // Status is what says whether the bot is reachable at all.
  if (status.status === "rejected") throw status.reason;
  showStatus(status.value);
}

async function refreshServers() {
  const data = await getJSON("/api/servers");
  if (data.servers.map((s) => s.id).join() !== guilds.map((g) => g.id).join()) {
    // Idiot joined or left a server since the picker was filled.
    await loadMe();
  }
  Servers.show(data);
}

async function refreshSpending() {
  Spending.show(await getJSON("/api/spending"));
}

async function refreshGuildSettings() {
  if (!guildId) return;
  GuildSettings.show(await getJSON(`/api/guild-settings${guildQuery()}`), guildId);
}

async function refreshModeration() {
  if (!guildId) return;
  const [guildSettings, moderation, stats] = await Promise.all([
    getJSON(`/api/guild-settings${guildQuery()}`),
    getJSON(`/api/moderation${guildQuery()}`),
    getJSON(`/api/moderation/stats${guildQuery()}`),
  ]);
  GuildSettings.show(guildSettings, guildId);
  Moderation.show(moderation, stats, guildId);
}

async function refreshRowdiness() {
  if (!guildId) return;
  Rowdiness.show(await getJSON(`/api/rowdiness${guildQuery()}`), guildId);
}

async function refreshLogs() {
  const source = Logs.source();
  Logs.show(await getJSON(`/api/logs?source=${source}`), source);
}

async function refreshNotifications() {
  Notifications.show(await getJSON("/api/notifications"));
}

const REFRESHERS = {
  overview: refreshOverview,
  servers: refreshServers,
  spending: refreshSpending,
  features: refreshGuildSettings,
  voice: refreshGuildSettings,
  moderation: refreshModeration,
  rowdiness: refreshRowdiness,
  logs: refreshLogs,
  notifications: refreshNotifications,
};

// Polling

let timer = null;

async function refresh() {
  clearTimeout(timer);
  // The bell is on every page. Its failures show through the page's own request.
  const bell = getJSON("/api/notifications/unread").then((data) => Notifications.showUnread(data.unread), () => {});
  try {
    // Missing if the bot was unreachable when the page opened.
    if (!csrf) await loadMe();
    await REFRESHERS[currentView()]();
    await bell;
    $("offline-bar").hidden = true;
  } catch (err) {
    if (err instanceof LoggedOut) return;
    $("offline-bar").hidden = false;
  }
  timer = setTimeout(refresh, REFRESH_MS);
}

async function main() {
  // Charts measure their labels once, so wait for Inter or they size for the fallback font.
  await document.fonts.ready;
  setUpUserMenu();
  setUpPicker();
  Servers.init((id) => {
    pickGuild(id);
    location.hash = "#features";
  });
  Spending.init(postJSON);
  GuildSettings.init(postJSON);
  Moderation.init(postJSON);
  Rowdiness.init(postJSON, getJSON);
  Logs.init(refresh);
  Notifications.init(postJSON, getJSON);
  window.addEventListener("hashchange", showView);
  try {
    await loadMe();
  } catch (err) {
    if (err instanceof LoggedOut) return;
    $("offline-bar").hidden = false;
  }
  showView();
}

main();
