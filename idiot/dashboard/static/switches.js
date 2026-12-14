"use strict";

// Per-server settings: every switch with data-setting and every form with
// class guild-form, on any page. app.js owns polling and calls show(data, guildId).
window.GuildSettings = (() => {
  const $ = (id) => document.getElementById(id);

  let post = null;
  let currentGuild = null;
  let filledFor = null;
  // Switches waiting on a save keep what the user set until the reply arrives.
  const saving = new Set();

  async function save(values) {
    return post("/api/guild-settings", { guild: currentGuild, values });
  }

  // Switches

  async function onSwitch(event) {
    const input = event.target;
    const name = input.dataset.setting;
    // The same switch can be on two pages (Moderation is on Features too), so use this one's row.
    const error = input.closest("li").querySelector(".field-error");
    saving.add(name);
    error.textContent = "";
    let result;
    try {
      result = await save({ [name]: input.checked });
    } finally {
      saving.delete(name);
    }
    const { ok, data } = result;
    if (!ok) {
      input.checked = !input.checked;
      error.textContent = data.error || (data.errors && data.errors[name]) || "Couldn't save";
    }
  }

  function showSwitches(values) {
    for (const input of document.querySelectorAll("input[data-setting]")) {
      if (!saving.has(input.dataset.setting)) input.checked = values[input.dataset.setting];
    }
  }

  // Forms. Inputs with data-scale show the value multiplied (0.35 as 35%).

  function fillForm(form, values) {
    for (const input of form.elements) {
      if (!input.name || !(input.name in values)) continue;
      const value = values[input.name];
      const scale = Number(input.dataset.scale || 1);
      if (Array.isArray(value)) {
        input.value = value.join("\n");
      } else {
        input.value = scale === 1 ? value : Math.round(value * scale);
      }
    }
  }

  function readForm(form) {
    const values = {};
    for (const input of form.elements) {
      if (!input.name) continue;
      const text = input.value.trim();
      if (input.type !== "number") {
        values[input.name] = text;
      } else if (/^\d+(\.\d+)?$/.test(text)) {
        values[input.name] = Number(text) / Number(input.dataset.scale || 1);
      } else {
        // Sent as typed, so the server's error shows.
        values[input.name] = text;
      }
    }
    return values;
  }

  function showFormErrors(form, errors) {
    for (const el of form.querySelectorAll(".field-error")) {
      const input = form.elements[el.dataset.for];
      let message = errors[el.dataset.for] || "";
      if (message && input && input.dataset.scale) message = "Must be between 0 and 100";
      el.textContent = message;
    }
  }

  async function onSubmit(event) {
    event.preventDefault();
    const form = event.target;
    const status = form.querySelector(".form-status");
    status.textContent = "Saving";
    const { ok, data } = await save(readForm(form));
    showFormErrors(form, data.errors || {});
    if (ok) {
      fillForm(form, data.settings);
      status.textContent = "Saved";
    } else {
      status.textContent = data.error || "Fix the fields above";
    }
  }

  // Voice call

  function showCall(voice) {
    $("voice-call").textContent = voice.in_call ? `In call: ${voice.channel}` : "Not in a call";
    $("voice-leave").hidden = !voice.in_call;
    $("voice-leave").disabled = false;
  }

  async function leaveCall() {
    $("voice-leave").disabled = true;
    const { ok, data } = await post("/api/voice/leave", { guild: currentGuild });
    $("voice-leave-error").textContent = ok ? "" : data.error || "Couldn't leave";
  }

  return {
    init(postJSON) {
      post = postJSON;
      for (const input of document.querySelectorAll("input[data-setting]")) {
        input.addEventListener("change", onSwitch);
      }
      for (const form of document.querySelectorAll(".guild-form")) {
        form.addEventListener("submit", onSubmit);
      }
      $("voice-leave").addEventListener("click", leaveCall);
    },

    show(data, guildId) {
      currentGuild = guildId;
      showSwitches(data.settings);
      showCall(data.voice);
      // Forms are filled when the server changes, not on every poll, so typing isn't overwritten.
      if (filledFor !== guildId) {
        $("tts-voice").replaceChildren(...data.tts_voices.map((name) => new Option(name, name)));
        for (const form of document.querySelectorAll(".guild-form")) {
          fillForm(form, data.settings);
          showFormErrors(form, {});
          form.querySelector(".form-status").textContent = "";
        }
        filledFor = guildId;
      }
    },

    // Names of the switches that are off, for the Overview.
    turnedOff(settings) {
      const names = [];
      for (const input of document.querySelectorAll("#view-features input[data-setting]")) {
        if (settings[input.dataset.setting] === false) {
          names.push(input.closest("label").querySelector(".switch-label").textContent);
        }
      }
      return names;
    },
  };
})();
