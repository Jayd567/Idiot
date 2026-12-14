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

  let post = null;
  let currentGuild = null;

  function text(tag, className, value) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    el.textContent = value;
    return el;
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

  function caseRow(c) {
    const row = document.createElement("li");

    const head = document.createElement("p");
    head.className = "case-head";
    head.append(text("span", `case-action action-${c.action}`, ACTIONS[c.action] || c.action));
    if (typeof c.confidence === "number") head.append(text("span", "detail", `${Math.round(c.confidence)}%`));
    const where = c.channel_name ? ` in #${c.channel_name}` : "";
    head.append(text("span", "", `${c.author_name || "Someone"}${where}`));
    if (c.created_at) {
      head.append(text("span", "detail case-time", new Date(c.created_at * 1000).toLocaleString(undefined, TIME_FORMAT)));
    }
    row.append(head);

    if (c.content) row.append(text("p", "case-content", c.content));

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
    } else {
      const error = text("span", "field-error", "");
      actions.append(
        feedbackButton("Correct", c.id, "confirmed", error),
        feedbackButton("False positive", c.id, "false_positive", error),
        error,
      );
    }
    row.append(actions);
    return row;
  }

  function showCases(cases) {
    // Leave the list alone while a "Why" is open, so polling doesn't snap it shut.
    if (document.querySelector("#cases details[open]")) return;
    $("cases").replaceChildren(...cases.map(caseRow));
    $("cases-empty").hidden = cases.length > 0;
  }

  return {
    init(postJSON) {
      post = postJSON;
      $("log-channel").addEventListener("change", saveLogChannel);
      $("lock").addEventListener("click", () => setLocked("lock"));
      $("unlock").addEventListener("click", () => setLocked("unlock"));
    },

    show(data, guildId) {
      currentGuild = guildId;
      showLogChannel(data.log_channel, data.channels);
      showLockdown(data.lockdown);
      showCases(data.cases);
    },
  };
})();
