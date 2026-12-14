"use strict";

// Logs view. app.js polls /api/logs for Logs.source() and calls Logs.show(data, source).
// Filtering and search run here, on the last 1,000 lines the server sends.
window.Logs = (() => {
  const $ = (id) => document.getElementById(id);
  const RANK = { DEBUG: 0, INFO: 1, WARNING: 2, ERROR: 3, CRITICAL: 4 };

  let last = null;

  function line(entry) {
    const row = document.createElement("div");
    row.className = `log-line log-${entry.level.toLowerCase()}`;
    const time = document.createElement("span");
    time.className = "log-time";
    time.textContent = entry.time;
    const level = document.createElement("span");
    level.className = "log-level";
    level.textContent = entry.level;
    const message = document.createElement("span");
    message.className = "log-message";
    message.textContent = entry.source === "claude-bot" || entry.source === "idiot-voice"
      ? entry.message
      : `${entry.source}: ${entry.message}`;
    row.append(time, level, message);
    return row;
  }

  function render() {
    if (last === null) return;
    const minimum = RANK[$("log-level").value];
    const search = $("log-search").value.trim().toLowerCase();
    const shown = last.lines.filter((entry) =>
      (RANK[entry.level] ?? RANK.INFO) >= minimum
      && (!search || `${entry.source} ${entry.message}`.toLowerCase().includes(search)));

    const box = $("log-box");
    const following = $("log-follow").checked;
    // Old lines drop off the top as new ones arrive, so pin the first line in view.
    const anchor = following ? null : [...box.children].find((row) => row.offsetTop + row.offsetHeight > box.scrollTop);
    const anchorText = anchor?.textContent;
    const anchorOffset = anchor ? anchor.offsetTop - box.scrollTop : 0;
    box.replaceChildren(...shown.map(line));
    if (following) {
      box.scrollTop = box.scrollHeight;
    } else if (anchor) {
      const same = [...box.children].find((row) => row.textContent === anchorText);
      if (same) box.scrollTop = same.offsetTop - anchorOffset;
    }

    let note = `${shown.length} of the last ${last.lines.length} lines`;
    if (!last.found) note = "No log file yet.";
    else if (last.lines.length === 0) note = "The log is empty.";
    $("log-note").textContent = note;
  }

  return {
    init(refresh) {
      $("log-source").addEventListener("change", () => {
        last = null;
        $("log-box").replaceChildren();
        refresh();
      });
      $("log-level").addEventListener("change", render);
      $("log-search").addEventListener("input", render);
      $("log-follow").addEventListener("change", render);
      // Scrolling up to read stops following; ticking the box again starts it.
      $("log-box").addEventListener("scroll", () => {
        const box = $("log-box");
        if (box.scrollHeight - box.scrollTop - box.clientHeight > 4) $("log-follow").checked = false;
      });
    },

    source() {
      return $("log-source").value;
    },

    show(data, source) {
      // A reply for the log that was showing before a switch.
      if (source !== $("log-source").value) return;
      // Redrawing the same lines would clear any text being selected.
      const newest = (d) => JSON.stringify(d.lines.at(-1) ?? null);
      const same = last !== null && last.lines.length === data.lines.length && newest(last) === newest(data);
      last = data;
      if (!same) render();
    },
  };
})();
