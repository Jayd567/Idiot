"use strict";

// Moderation view, apart from its switches and thresholds (switches.js does
// those). app.js owns polling and calls Moderation.show(data, guildId).
window.Moderation = (() => {
  const $ = (id) => document.getElementById(id);

  const ACTIONS = {
    flag: "Flagged",
    delete: "Deleted",
    quarantine: "Quarantined",
    missed: "Reported as missed",
  };
  const OUTCOMES = {
    confirmed: "Marked correct",
    false_positive: "Marked false positive",
    false_negative: "Reported by a mod",
  };
  const TIME_FORMAT = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };
  // Same palette and order as Spending's, checked with the dataviz validator.
  const SERIES = [
    { key: "flag", label: "Flagged", color: "#3b9eff" },
    { key: "delete", label: "Deleted", color: "#e76624" },
    { key: "quarantine", label: "Quarantined", color: "#00a888" },
  ];
  const CATEGORY_SERIES = [{ key: "count", label: "Cases", color: "#3b9eff" }];

  let post = null;
  let currentGuild = null;
  let exemptFor = null;
  // Kept here so the list redrawing on the next poll doesn't wipe it.
  const unbanErrors = new Map();
  const charts = {};

  function text(tag, className, value) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    el.textContent = value;
    return el;
  }

  // Graphs

  const count = (value) => (Number.isInteger(value) ? String(value) : "");

  // Returns false (and shows why) when there's nothing to draw.
  function showChartBox(name, entries, hasData) {
    const empty = $(`${name}-empty`);
    const canvas = $(`${name}-chart`);
    if (entries === null) {
      empty.textContent = "Moderation history needs Redis.";
    } else if (!hasData) {
      empty.textContent = "No moderation in the last 30 days.";
    }
    const drawn = entries !== null && hasData;
    empty.hidden = drawn;
    canvas.hidden = !drawn;
    canvas.closest(".card").querySelector("details").hidden = !drawn;
    return drawn;
  }

  function showStats(stats) {
    const daily = stats.daily;
    const anyDaily = daily !== null && daily.some((day) => SERIES.some((s) => day[s.key] > 0));
    if (showChartBox("mod-daily", daily, anyDaily)) {
      charts.daily ??= Charts.stacked($("mod-daily-chart"), SERIES, count);
      const labels = daily.map((day) => Charts.dayLabel(day.day));
      Charts.update(charts.daily, labels, daily, SERIES);
      Charts.table($("mod-daily-table"), labels, daily, SERIES, count);
    }

    const categories = stats.categories;
    if (showChartBox("mod-category", categories, categories !== null && categories.length > 0)) {
      charts.categories ??= Charts.bars($("mod-category-chart"), "Cases", CATEGORY_SERIES[0].color, count);
      const labels = categories.map((c) => c.category);
      Charts.update(charts.categories, labels, categories, CATEGORY_SERIES);
      Charts.table($("mod-category-table"), labels, categories, CATEGORY_SERIES, count);
    }
  }

  // Mod-log channel

  function showLogChannel(logChannel, channels) {
    const select = $("log-channel");
    // Rebuilding while it's open would close it.
    if (document.activeElement === select) return;
    const options = channels.map((c) => new Option(`#${c.name}`, c.id));
    if (!logChannel.id) {
      options.unshift(new Option("Not set", ""));
    } else if (!channels.some((c) => c.id === logChannel.id)) {
      options.unshift(new Option(`#${logChannel.name || "unknown"} (another server)`, logChannel.id));
    }
    select.replaceChildren(...options);
    select.value = logChannel.id || "";
  }

  async function saveLogChannel() {
    const select = $("log-channel");
    if (!select.value) return;
    const { ok, data } = await post("/api/moderation/log-channel", { guild: currentGuild, channel_id: select.value });
    $("log-channel-error").textContent = ok ? "" : data.error || "Couldn't save";
  }

  // Lockdown

  function showLockdown(lockdown) {
    const { locked, total } = lockdown;
    $("lockdown-state").textContent = locked === 0 ? "Not locked" : `${locked} of ${total} channels locked`;
  }

  async function setLocked(action) {
    const question = action === "lock"
      ? "Lock the server? Nobody without a role override will be able to send messages."
      : "Unlock every text channel?";
    if (!confirm(question)) return;
    const status = $("lockdown-status");
    status.textContent = action === "lock" ? "Locking" : "Unlocking";
    const { ok, data } = await post("/api/moderation/lockdown", { guild: currentGuild, action });
    if (!ok) {
      status.textContent = data.error || "Couldn't change it";
      return;
    }
    const verb = action === "lock" ? "Locked" : "Unlocked";
    status.textContent = `${verb} ${data.changed} channels` + (data.failed ? `, failed on ${data.failed}` : "");
  }

  // Exemptions

  function fillExempt(select, options, chosen) {
    const picked = new Set(chosen);
    // Saved IDs whose role or channel is gone still show, so saving doesn't drop them silently.
    const known = new Set(options.map((o) => o.id));
    const missing = chosen.filter((id) => !known.has(id)).map((id) => ({ id, name: `${id} (deleted)` }));
    select.replaceChildren(...[...options, ...missing].map((o) => {
      const option = new Option(o.name, o.id);
      option.selected = picked.has(o.id);
      return option;
    }));
  }

  function showExempt(data, guildId) {
    if (exemptFor === guildId) return;
    fillExempt($("exempt-roles"), data.roles, data.exempt.role_ids);
    fillExempt($("exempt-channels"), data.channels.map((c) => ({ id: c.id, name: `#${c.name}` })), data.exempt.channel_ids);
    $("exempt-status").textContent = "";
    exemptFor = guildId;
  }

  async function saveExempt() {
    const picked = (select) => [...select.selectedOptions].map((o) => o.value);
    const status = $("exempt-status");
    status.textContent = "Saving";
    const { ok, data } = await post("/api/guild-settings", {
      guild: currentGuild,
      values: { exempt_role_ids: picked($("exempt-roles")), exempt_channel_ids: picked($("exempt-channels")) },
    });
    status.textContent = ok ? "Saved" : data.error || Object.values(data.errors || {})[0] || "Couldn't save";
  }

  // Raids

  function unbanButton(label, batch, userIds, error) {
    const button = text("button", "button", label);
    button.type = "button";
    button.addEventListener("click", async () => {
      if (!confirm(`Unban ${userIds.length === 1 ? "this account" : `${userIds.length} accounts`}?`)) return;
      button.disabled = true;
      const { ok, data } = await post("/api/moderation/raid-unban", { guild: currentGuild, batch_id: batch.id, user_ids: userIds });
      if (!ok) {
        error.textContent = data.error || "Couldn't unban";
        button.disabled = false;
        return;
      }
      unbanErrors.set(batch.id, data.failed ? `Couldn't unban ${data.failed}. The bot may be missing Ban Members.` : "");
      button.closest("#raid-batches > li").replaceWith(batchRow(data.batch));
    });
    return button;
  }

  function batchRow(batch) {
    const row = document.createElement("li");
    const unbanned = new Set(batch.unbanned);
    const still = batch.users.filter((u) => !unbanned.has(u.id));
    const error = text("span", "field-error", unbanErrors.get(batch.id) || "");

    const head = document.createElement("p");
    head.className = "case-head";
    head.append(text("span", "case-action action-delete", `Banned ${batch.users.length}`));
    if (unbanned.size) head.append(text("span", "detail", `${unbanned.size} unbanned since`));
    head.append(text("span", "detail case-time", new Date(batch.at * 1000).toLocaleString(undefined, TIME_FORMAT)));
    row.append(head);

    const details = document.createElement("details");
    details.append(text("summary", "", "Accounts"));
    const list = document.createElement("ul");
    list.className = "cases";
    for (const user of batch.users) {
      const item = document.createElement("li");
      const line = document.createElement("p");
      line.className = "form-actions";
      line.append(text("span", "", user.name), text("span", "detail", user.id));
      if (unbanned.has(user.id)) {
        line.append(text("span", "detail", "Unbanned"));
      } else {
        line.append(unbanButton("Unban", batch, [user.id], error));
      }
      item.append(line);
      list.append(item);
    }
    details.append(list);
    row.append(details);

    if (still.length > 1) {
      const actions = document.createElement("p");
      actions.className = "form-actions";
      actions.append(unbanButton("Unban all", batch, still.map((u) => u.id), error), error);
      row.append(actions);
    } else {
      row.append(error);
    }
    return row;
  }

  function showRaid(raid) {
    $("raid-intent-off").hidden = raid.watching_joins;
    if (document.querySelector("#raid-batches details[open]")) return;
    const batches = raid.batches || [];
    $("raid-batches").replaceChildren(...batches.map(batchRow));
    $("raid-batches-empty").hidden = batches.length > 0;
    $("raid-batches-empty").textContent = raid.batches === null ? "Raid history needs Redis." : "No raids yet.";
  }

  // Cases

  function feedbackButton(label, decisionId, outcome, error) {
    const button = text("button", "button", label);
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      const { ok, data } = await post("/api/moderation/feedback", { decision_id: decisionId, outcome });
      if (!ok) {
        error.textContent = data.error || "Couldn't save";
        button.disabled = false;
      }
    });
    return button;
  }

  function caseRow(c, withFeedback = true) {
    const row = document.createElement("li");

    const head = document.createElement("p");
    head.className = "case-head";
    if (c.case) head.append(text("span", "detail", `#${c.case}`));
    head.append(text("span", `case-action action-${c.action}`, ACTIONS[c.action] || c.action));
    if (c.edited) head.append(text("span", "detail", "edited"));
    if (typeof c.confidence === "number") head.append(text("span", "detail", `${Math.round(c.confidence)}%`));
    const where = c.channel_name ? ` in #${c.channel_name}` : "";
    head.append(text("span", "", `${c.author_name || "Someone"}${where}`));
    if (c.created_at) {
      head.append(text("span", "detail case-time", new Date(c.created_at * 1000).toLocaleString(undefined, TIME_FORMAT)));
    }
    row.append(head);

    if (c.content) row.append(text("p", "case-content", c.content));
    if (c.punishment) row.append(text("p", "detail", c.punishment));

    if (c.reasoning) {
      const details = document.createElement("details");
      details.append(text("summary", "", "Why"));
      details.append(text("p", "detail", `${c.category ? `${c.category}: ` : ""}${c.reasoning}`));
      row.append(details);
    }

    const actions = document.createElement("p");
    actions.className = "form-actions";
    if (c.outcome) {
      actions.append(text("span", "detail", OUTCOMES[c.outcome] || c.outcome));
    } else if (withFeedback) {
      const error = text("span", "field-error", "");
      actions.append(
        feedbackButton("Correct", c.id, "confirmed", error),
        feedbackButton("False positive", c.id, "false_positive", error),
        error,
      );
    }
    if (actions.childElementCount) row.append(actions);
    return row;
  }

  function showCases(cases) {
    // Leave the list alone while a "Why" is open, so polling doesn't snap it shut.
    if (document.querySelector("#cases details[open]")) return;
    $("cases").replaceChildren(...cases.map((c) => caseRow(c)));
    $("cases-empty").hidden = cases.length > 0;
  }

  return {
    init(postJSON) {
      post = postJSON;
      $("log-channel").addEventListener("change", saveLogChannel);
      $("lock").addEventListener("click", () => setLocked("lock"));
      $("unlock").addEventListener("click", () => setLocked("unlock"));
      $("exempt-save").addEventListener("click", saveExempt);
    },

    show(data, stats, guildId) {
      currentGuild = guildId;
      showStats(stats);
      showLogChannel(data.log_channel, data.channels);
      showLockdown(data.lockdown);
      showCases(data.cases);
      showExempt(data, guildId);
      showRaid(data.raid);
    },

    caseRow,

    flagsToday(stats) {
      return stats.today === null ? null : SERIES.reduce((sum, s) => sum + stats.today[s.key], 0);
    },
  };
})();
