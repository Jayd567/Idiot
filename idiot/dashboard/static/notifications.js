"use strict";

// The bell in the top bar and the Notifications view. app.js polls and calls
// Notifications.showUnread(count) on every page, and show(data) on this one.
window.Notifications = (() => {
  const $ = (id) => document.getElementById(id);
  const IN_MENU = 8;
  const TIME_FORMAT = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };

  let post = null;
  let get = null;
  let limitFilled = false;

  function text(tag, className, value) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    el.textContent = value;
    return el;
  }

  function itemRow(item) {
    const row = document.createElement("li");
    if (item.unread) row.className = "unread";
    const head = document.createElement("p");
    head.className = "notify-head";
    head.append(
      text("span", "notify-label", item.label),
      text("span", "detail", new Date(item.at * 1000).toLocaleString(undefined, TIME_FORMAT)),
    );
    row.append(head, text("p", "", item.text));
    return row;
  }

  function showItems(listId, emptyId, items) {
    $(listId).replaceChildren(...items.map(itemRow));
    $(emptyId).hidden = items.length > 0;
  }

  async function markRead() {
    const { ok } = await post("/api/notifications/read", {});
    if (ok) Notifications.showUnread(0);
  }

  // Bell

  function setUpBell() {
    const button = $("bell-button");
    const menu = $("bell-menu");
    const setOpen = (open) => {
      menu.hidden = !open;
      button.setAttribute("aria-expanded", String(open));
    };

    button.addEventListener("click", async (event) => {
      event.stopPropagation();
      if (!menu.hidden) {
        setOpen(false);
        return;
      }
      setOpen(true);
      try {
        const data = await get("/api/notifications");
        showItems("bell-items", "bell-empty", data.items.slice(0, IN_MENU));
        $("bell-empty").textContent = data.redis_offline ? "Redis is offline, so notifications can't be shown." : "Nothing yet.";
        if (data.items.some((item) => item.unread)) await markRead();
      } catch {
        $("bell-items").replaceChildren();
        $("bell-empty").textContent = "Can't reach the bot.";
        $("bell-empty").hidden = false;
      }
    });
    menu.addEventListener("click", (event) => event.stopPropagation());
    $("bell-menu").querySelector(".bell-all").addEventListener("click", () => setOpen(false));
    document.addEventListener("click", () => setOpen(false));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") setOpen(false);
    });
  }

  // DM settings

  function switchRow(event) {
    const row = document.createElement("li");
    const label = document.createElement("label");
    label.className = "switch-row";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.setAttribute("role", "switch");
    input.checked = event.dm;
    input.dataset.kind = event.kind;
    const error = text("span", "field-error", "");
    input.addEventListener("change", async () => {
      error.textContent = "";
      const { ok, data } = await post("/api/notifications/settings", { [`notify_dm_${event.kind}`]: input.checked });
      if (!ok) {
        input.checked = !input.checked;
        error.textContent = data.error || "Couldn't save";
      }
    });
    label.append(text("span", "switch-label", event.label), input);
    row.append(label, error);
    return row;
  }

  function showSwitches(events) {
    const list = $("notify-switches");
    // Rebuilding would drop focus from a switch someone is using.
    if (list.contains(document.activeElement)) return;
    list.replaceChildren(...events.map(switchRow));
  }

  async function saveLimit(event) {
    event.preventDefault();
    const form = $("notify-limit");
    const status = $("notify-limit-status");
    const error = form.querySelector(".field-error");
    status.textContent = "Saving";
    const raw = form.notify_daily_spend_usd.value.trim();
    const { ok, data } = await post("/api/notifications/settings", { notify_daily_spend_usd: raw });
    error.textContent = (data.errors && data.errors.notify_daily_spend_usd) || "";
    if (ok) {
      form.notify_daily_spend_usd.value = data.daily_spend_usd;
      status.textContent = "Saved";
    } else {
      status.textContent = data.error || "Fix the field above";
    }
  }

  return {
    init(postJSON, getJSON) {
      post = postJSON;
      get = getJSON;
      setUpBell();
      $("notify-limit").addEventListener("submit", saveLimit);
    },

    showUnread(count) {
      const badge = $("bell-count");
      badge.hidden = !count;
      badge.textContent = count > 99 ? "99+" : String(count);
    },

    show(data) {
      $("notify-offline").hidden = !data.redis_offline;
      showItems("notify-items", "notify-empty", data.items);
      showSwitches(data.events);
      if (!limitFilled) {
        $("notify-limit").notify_daily_spend_usd.value = data.daily_spend_usd;
        limitFilled = true;
      }
      if (data.items.some((item) => item.unread)) markRead();
    },
  };
})();
