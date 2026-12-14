"use strict";

// Spending & limits view. app.js owns polling and calls Spending.show(data).
window.Spending = (() => {
  // Checked with the dataviz palette validator against the card colour.
  const SERIES = [
    { key: "mention", label: "Mentions", color: "#3b9eff" },
    { key: "reaction", label: "Reactions", color: "#e76624" },
    { key: "voice", label: "Voice", color: "#00a888" },
  ];

  const $ = (id) => document.getElementById(id);

  let post = null;
  let formFilled = false;
  const charts = {};

  function hourLabel(entry) {
    return new Date(entry.start * 1000).toLocaleTimeString([], { hour: "numeric" });
  }

  function dayLabel(entry) {
    return Charts.dayLabel(entry.day);
  }

  function axisMoney(value) {
    if (value === 0) return "$0";
    return `$${value.toFixed(value < 0.01 ? 3 : 2)}`;
  }

  function showChart(name, entries, labelFor) {
    const canvas = $(`${name}-chart`);
    $(`${name}-empty`).hidden = entries !== null;
    canvas.hidden = entries === null;
    if (entries === null) return;

    charts[name] ??= Charts.stacked(canvas, SERIES, axisMoney, formatMoney);
    const labels = entries.map(labelFor);
    Charts.update(charts[name], labels, entries, SERIES);
    Charts.table($(`${name}-table`), labels, entries, SERIES, formatMoney);
  }

  function cell(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  }

  function actionButton(label, path, userId) {
    const button = cell("button", label);
    button.type = "button";
    button.className = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      await post(path, { user_id: userId });
    });
    return button;
  }

  function showUsers(users, budget) {
    const rows = users.map((user) => {
      const row = document.createElement("li");
      row.append(cell("span", user.name));
      if (user.exempt) {
        row.append(cell("span", `${formatMoney(user.spent)} · no limit`));
        row.lastChild.className = "detail";
        row.append(document.createElement("span"));
      } else {
        row.append(cell("span", `${formatMoney(user.spent)} of ${formatMoney(budget)}`));
        row.lastChild.className = "detail";
        row.append(budget ? meter(user.spent, budget) : meter(1, 1));
      }
      row.append(actionButton("Reset", "/api/spending/reset", user.id));
      return row;
    });
    $("user-spend").replaceChildren(...rows);
    $("user-spend-empty").hidden = users.length > 0;
  }

  function meter(spent, cap) {
    const bar = document.createElement("span");
    bar.className = "meter";
    const fill = document.createElement("span");
    fill.className = spent >= cap ? "meter-fill full" : "meter-fill";
    fill.style.width = `${Math.min(100, (spent / cap) * 100)}%`;
    bar.append(fill);
    return bar;
  }

  function showServers(servers, cap) {
    const rows = servers.map((server) => {
      const row = document.createElement("li");
      row.append(cell("span", server.name));
      row.append(cell("span", cap ? `${formatMoney(server.spent)} of ${formatMoney(cap)}` : formatMoney(server.spent)));
      row.lastChild.className = "detail";
      row.append(cap ? meter(server.spent, cap) : document.createElement("span"));
      row.append(document.createElement("span"));
      return row;
    });
    $("server-spend").replaceChildren(...rows);
    $("server-spend-empty").hidden = servers.length > 0;
  }

  function showLockouts(lockouts) {
    const rows = lockouts.map((lockout) => {
      const row = document.createElement("li");
      row.append(cell("span", lockout.name));
      row.append(cell("span", `${formatDuration(lockout.seconds_left)} left`));
      row.lastChild.className = "detail";
      row.append(document.createElement("span"));
      row.append(actionButton("Unlock", "/api/spending/unlock", lockout.id));
      return row;
    });
    $("lockouts").replaceChildren(...rows);
    $("lockouts-empty").hidden = lockouts.length > 0;
  }

  // Limits form

  function fillForm(values) {
    const form = $("limits");
    form.daily_server_cap_usd.value = values.daily_server_cap_usd;
    form.weekly_cap_usd.value = values.weekly_cap_usd;
    form.mention_hourly_budget_usd.value = values.mention_hourly_budget_usd;
    form.mention_spam_max.value = values.mention_spam_max;
    form.mention_spam_window_seconds.value = values.mention_spam_window_seconds;
    form.lockout_minutes.value = Math.round(values.mention_spam_lockout_seconds / 60);
    form.mention_budget_exempt_user_ids.value = values.mention_budget_exempt_user_ids.join("\n");
  }

  function showErrors(errors) {
    for (const el of document.querySelectorAll("#limits .field-error")) {
      let message = errors[el.dataset.for] || "";
      if (message && el.dataset.for === "mention_spam_lockout_seconds") {
        message = "Lockout must be between 1 and 1440 minutes";
      }
      el.textContent = message;
    }
  }

  function readForm() {
    const form = $("limits");
    const minutes = form.lockout_minutes.value.trim();
    return {
      daily_server_cap_usd: form.daily_server_cap_usd.value.trim(),
      weekly_cap_usd: form.weekly_cap_usd.value.trim(),
      mention_hourly_budget_usd: form.mention_hourly_budget_usd.value.trim(),
      mention_spam_max: form.mention_spam_max.value.trim(),
      mention_spam_window_seconds: form.mention_spam_window_seconds.value.trim(),
      // Sent as text when it isn't a number, so the server's error shows.
      mention_spam_lockout_seconds: /^\d+$/.test(minutes) ? String(Number(minutes) * 60) : minutes,
      mention_budget_exempt_user_ids: form.mention_budget_exempt_user_ids.value
        .split("\n").map((line) => line.trim()).filter(Boolean),
    };
  }

  async function save(event) {
    event.preventDefault();
    const status = $("limits-status");
    status.textContent = "Saving";
    const { ok, data } = await post("/api/spending/settings", readForm());
    showErrors(data.errors || {});
    if (ok) {
      fillForm(data.settings);
      status.textContent = "Saved";
    } else {
      status.textContent = data.error || "Fix the fields above";
    }
  }

  return {
    init(postJSON) {
      post = postJSON;
      $("limits").addEventListener("submit", save);
    },

    show(data) {
      $("spend-partial").hidden = !data.redis_offline;
      $("spend-hour").textContent = formatMoney(data.this_hour);
      $("spend-today").textContent = formatMoney(data.today);
      const weekly = data.settings.weekly_cap_usd;
      $("spend-week").textContent = formatMoney(data.week);
      $("spend-week-cap").textContent = weekly ? `of ${formatMoney(weekly)} cap` : "No cap";
      showServers(data.servers_today, data.settings.daily_server_cap_usd);
      $("spend-lockout-count").textContent = data.lockouts.length;
      showChart("hourly", data.hourly, hourLabel);
      showChart("daily", data.daily, dayLabel);
      showUsers(data.users, data.settings.mention_hourly_budget_usd);
      showLockouts(data.lockouts);
      if (!formFilled) {
        fillForm(data.settings);
        formFilled = true;
      }
    },
  };
})();
