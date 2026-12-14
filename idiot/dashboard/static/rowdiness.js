"use strict";

// Rowdiness view. app.js owns polling and calls Rowdiness.show(data, guildId).
window.Rowdiness = (() => {
  const $ = (id) => document.getElementById(id);
  const COLUMNS = [
    ["score", "Score"],
    ["flag", "Flags"],
    ["delete", "Deletions"],
    ["quarantine", "Quarantines"],
    ["lockout", "Spam lockouts"],
  ];

  let post = null;
  let get = null;
  let currentGuild = null;
  let selected = null; // {id, name}

  function cell(tag, value) {
    const el = document.createElement(tag);
    el.textContent = value;
    return el;
  }

  const label = (user) => (user.name === "Unknown user" ? `Unknown user (${user.id})` : user.name);

  function markSelected() {
    for (const button of document.querySelectorAll("#rowdy-table button")) {
      button.setAttribute("aria-pressed", String(button.dataset.user === selected?.id));
    }
  }

  function showTable(users) {
    const head = document.createElement("tr");
    for (const title of ["", "Name", ...COLUMNS.map(([, label]) => label)]) head.append(cell("th", title));
    const rows = users.map((user, i) => {
      const row = document.createElement("tr");
      row.append(cell("th", String(i + 1)));
      const name = document.createElement("td");
      const button = cell("button", label(user));
      button.type = "button";
      button.className = "link-button";
      button.dataset.user = user.id;
      button.addEventListener("click", () => select(user));
      name.append(button);
      row.append(name);
      for (const [key] of COLUMNS) row.append(cell("td", String(user[key])));
      return row;
    });
    $("rowdy-table").replaceChildren(head, ...rows);
    markSelected();
    $("rowdy-table").hidden = users.length === 0;
    $("rowdy-empty").hidden = users.length > 0;
  }

  async function select(user) {
    selected = { id: user.id, name: label(user) };
    markSelected();
    $("rowdy-detail").hidden = false;
    $("rowdy-name").textContent = selected.name;
    $("rowdy-status").textContent = "";
    $("rowdy-cases").replaceChildren();
    $("rowdy-cases-empty").hidden = true;
    const guild = currentGuild;
    const data = await get(`/api/rowdiness/user?guild=${guild}&user=${user.id}`);
    if (selected?.id !== user.id || guild !== currentGuild) return;
    $("rowdy-cases").replaceChildren(...data.cases.map((c) => Moderation.caseRow(c, false)));
    $("rowdy-cases-empty").hidden = data.cases.length > 0;
  }

  async function reset() {
    if (!selected) return;
    if (!confirm(`Reset ${selected.name}'s history? Their score goes back to zero, and moderation stops counting their past cases when deciding how strict to be.`)) return;
    const status = $("rowdy-status");
    status.textContent = "Resetting";
    const { ok, data } = await post("/api/rowdiness/reset", { guild: currentGuild, user_id: selected.id });
    if (!ok) {
      status.textContent = data.error || "Couldn't reset";
      return;
    }
    document.querySelector(`#rowdy-table button[data-user="${selected.id}"]`)?.closest("tr").remove();
    selected = null;
    $("rowdy-detail").hidden = true;
  }

  return {
    init(postJSON, getJSON) {
      post = postJSON;
      get = getJSON;
      $("rowdy-reset").addEventListener("click", reset);
    },

    show(data, guildId) {
      if (guildId !== currentGuild) {
        selected = null;
        $("rowdy-detail").hidden = true;
      }
      currentGuild = guildId;
      $("rowdy-offline").hidden = !data.redis_offline;
      showTable(data.users);
    },
  };
})();
