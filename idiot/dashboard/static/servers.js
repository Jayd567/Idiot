"use strict";

// Servers view. app.js owns polling and calls Servers.show(data).
window.Servers = (() => {
  const $ = (id) => document.getElementById(id);

  let open = null;
  let shown = "";

  function el(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  const count = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

  function icon(server) {
    if (!server.icon_url) {
      const letter = server.name.match(/[\p{L}\p{N}]/u);
      return el("span", "server-icon", letter ? letter[0].toUpperCase() : "?");
    }
    const img = el("img", "server-icon");
    img.alt = "";
    img.src = server.icon_url;
    return img;
  }

  function text(name, lines) {
    const block = el("div", "server-text");
    block.append(el("span", "server-name", name));
    for (const line of lines.filter(Boolean)) block.append(el("span", "server-meta", line));
    return block;
  }

  function addRow(server) {
    const link = el("a", "button button-primary", "Add");
    link.href = server.invite_url;
    link.target = "_blank";
    link.rel = "noopener";
    link.setAttribute("aria-label", `Add Idiot to ${server.name}`);
    const row = document.createElement("li");
    row.append(icon(server), text(server.name, []), link);
    return row;
  }

  function serverRow(server) {
    const facts = [
      count(server.members, "member", "members"),
      server.settings.moderation_enabled ? "Moderation on" : "Moderation off",
      server.call && `In call: ${server.call}`,
      server.flags_today !== null && count(server.flags_today, "flag today", "flags today"),
    ].filter(Boolean).join(" · ");
    const off = GuildSettings.turnedOff(server.settings);

    const button = el("button", "button", "Open");
    button.type = "button";
    button.setAttribute("aria-label", `Open ${server.name}`);
    button.addEventListener("click", () => open(server.id));

    const row = document.createElement("li");
    row.append(icon(server), text(server.name, [
      facts,
      off.length && `Turned off: ${off.join(", ")}`,
      !server.member && "You're not in this server",
    ]), button);
    return row;
  }

  function showAdd(canAdd) {
    const empty = $("servers-add-empty");
    $("servers-add").replaceChildren(...(canAdd || []).map(addRow));
    if (canAdd === null) empty.textContent = "Log in again to see the servers you can add him to.";
    else empty.textContent = "Idiot is already in every server you manage.";
    empty.hidden = Boolean(canAdd?.length);
  }

  return {
    init(openServer) {
      open = openServer;
    },

    show(data) {
      // Unchanged polls leave the rows alone, so a focused button keeps its focus.
      const key = JSON.stringify(data);
      if (key === shown) return;
      shown = key;

      const overall = data.overall;
      $("servers-count").textContent = overall.servers.toLocaleString();
      $("servers-members").textContent = overall.members.toLocaleString();
      $("servers-flags").textContent = overall.flags_today === null ? "-" : overall.flags_today.toLocaleString();
      $("servers-flags-note").hidden = overall.flags_today !== null;
      $("servers-calls").textContent = overall.calls.toLocaleString();

      showAdd(data.can_add);
      $("servers-list").replaceChildren(...data.servers.map(serverRow));
      $("servers-empty").hidden = data.servers.length > 0;
    },
  };
})();
