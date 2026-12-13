"use strict";

// Spending & limits view. app.js owns polling and calls Spending.show(data).
window.Spending = (() => {
  // Checked with the dataviz palette validator against the card colour.
  const SERIES = [
    { key: "mention", label: "Mentions", color: "#3b9eff" },
    { key: "reaction", label: "Reactions", color: "#e76624" },
    { key: "voice", label: "Voice", color: "#00a888" },
  ];
  const CARD = "#2a2d33";
  const TEXT = "#e6e7e9";
  const MUTED = "#9a9ea6";
  const GRID = "rgba(54, 58, 65, 0.5)";

  const $ = (id) => document.getElementById(id);
  const total = (entry) => SERIES.reduce((sum, s) => sum + entry[s.key], 0);

  let post = null;
  let formFilled = false;
  const charts = {};

  function hourLabel(entry) {
    return new Date(entry.start * 1000).toLocaleTimeString([], { hour: "numeric" });
  }

  function dayLabel(entry) {
    const [year, month, day] = entry.day.split("-").map(Number);
    return new Date(year, month - 1, day).toLocaleDateString([], { month: "short", day: "numeric" });
  }

  // Only the top non-empty segment of a stack gets rounded corners.
  function topRadius(context) {
    const { dataIndex, datasetIndex, chart } = context;
    const datasets = chart.data.datasets;
    if (!datasets[datasetIndex].data[dataIndex]) return 0;
    const above = datasets.slice(datasetIndex + 1).some((d) => d.data[dataIndex] > 0);
    return above ? 0 : { topLeft: 4, topRight: 4 };
  }

  function axisMoney(value) {
    if (value === 0) return "$0";
    return `$${value.toFixed(value < 0.01 ? 3 : 2)}`;
  }

  function makeChart(canvas) {
    return new Chart(canvas, {
      type: "bar",
      data: {
        labels: [],
        datasets: SERIES.map((s) => ({
          label: s.label,
          data: [],
          backgroundColor: s.color,
          borderColor: CARD,
          borderWidth: { top: 2 },
          borderSkipped: "start",
          borderRadius: topRadius,
        })),
      },
      options: {
        animation: false,
        maintainAspectRatio: false,
        layout: { padding: { left: 4 } },
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { stacked: true, grid: { display: false }, ticks: { color: MUTED, maxRotation: 0, autoSkipPadding: 12 } },
          y: {
            stacked: true,
            beginAtZero: true,
            border: { display: false },
            grid: { color: GRID },
            ticks: { color: MUTED, maxTicksLimit: 5, callback: axisMoney },
          },
        },
        plugins: {
          legend: {
            position: "top",
            align: "end",
            labels: { color: TEXT, boxWidth: 10, boxHeight: 10, useBorderRadius: true, borderRadius: 2 },
          },
          tooltip: {
            callbacks: {
              label: (item) => ` ${item.dataset.label}: ${formatMoney(item.parsed.y)}`,
              footer: (items) => `Total: ${formatMoney(items.reduce((sum, item) => sum + item.parsed.y, 0))}`,
            },
          },
        },
      },
    });
  }

  function showChart(name, entries, labelFor) {
    const canvas = $(`${name}-chart`);
    $(`${name}-empty`).hidden = entries !== null;
    canvas.hidden = entries === null;
    if (entries === null) return;

    charts[name] ??= makeChart(canvas);
    const chart = charts[name];
    chart.data.labels = entries.map(labelFor);
    SERIES.forEach((s, i) => {
      chart.data.datasets[i].data = entries.map((entry) => entry[s.key]);
    });
    chart.update("none");
    showTable($(`${name}-table`), entries, labelFor);
  }

  function cell(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  }

  function showTable(table, entries, labelFor) {
    const head = document.createElement("tr");
    for (const title of ["", ...SERIES.map((s) => s.label), "Total"]) head.append(cell("th", title));
    const rows = entries.map((entry) => {
      const row = document.createElement("tr");
      row.append(cell("th", labelFor(entry)));
      for (const s of SERIES) row.append(cell("td", formatMoney(entry[s.key])));
      row.append(cell("td", formatMoney(total(entry))));
      return row;
    });
    table.replaceChildren(head, ...rows);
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
        const meter = document.createElement("span");
        meter.className = "meter";
        const fill = document.createElement("span");
        fill.className = user.spent >= budget ? "meter-fill full" : "meter-fill";
        fill.style.width = `${Math.min(100, budget ? (user.spent / budget) * 100 : 100)}%`;
        meter.append(fill);
        row.append(meter);
      }
      row.append(actionButton("Reset", "/api/spending/reset", user.id));
      return row;
    });
    $("user-spend").replaceChildren(...rows);
    $("user-spend-empty").hidden = users.length > 0;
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
      Chart.defaults.font.family = '"Inter", system-ui, sans-serif';
      Chart.defaults.color = MUTED;
      $("limits").addEventListener("submit", save);
    },

    show(data) {
      $("spend-partial").hidden = !data.redis_offline;
      $("spend-hour").textContent = formatMoney(data.this_hour);
      $("spend-today").textContent = formatMoney(data.today);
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
