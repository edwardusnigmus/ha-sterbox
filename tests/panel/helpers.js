// Panel uruchomiony w jsdom z podstawionym połączeniem do HA.
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const SOURCE = fs.readFileSync(path.join(
  __dirname, "../../custom_components/sterbox/frontend/sterbox-panel.js"), "utf8");

const COVER = {
  name: "Roleta", entity_type: "cover", up: "u", down: "d", stop: "s",
  state_up: "", state_dn: "", fb_up: "", fb_dn: "",
  val_up: 2, val_down: 2, val_stop: 2, priority: "medium", group: "",
};

const tick = () => new Promise(resolve => setTimeout(resolve, 10));

async function openPanel(vars, writeResult = { ok: true }) {
  const { window } = new JSDOM("<body></body>", { runScripts: "outside-only" });
  window.eval(SOURCE);
  const calls = [];
  const instance = {
    entry_id: "e", title: "S", name: "S", state: "loaded", online: true, host: "h",
    vars, groups: [], rev: "r1", cover_motion: {}, current_data: {}, read_errors: {}, auth_stats: {}, version: "0",
  };
  const panel = window.document.createElement("sterbox-panel");
  window.document.body.append(panel);
  let live;
  panel.hass = {
    callWS: async msg => {
      calls.push(msg);
      if (msg.type === "sterbox/get_instances") return { instances: [structuredClone(instance)] };
      if (msg.type === "sterbox/write_value") return writeResult;
      // Zachowanie integracji: zapis tylko z aktualnej listy
      if (msg.type === "sterbox/update_vars" || msg.type === "sterbox/update_groups") {
        if (msg.rev !== instance.rev) throw { code: "stale", message: "stara lista" };
        if (msg.vars) instance.vars = structuredClone(msg.vars);
        if (msg.groups) instance.groups = [...msg.groups];
        instance.rev += "+";
      }
      return { success: true, reloaded: false };
    },
    connection: { subscribeMessage: async callback => { live = callback; return () => {}; } },
  };
  await tick();
  return {
    window, calls, instance, panel, root: panel.shadowRoot, tick,
    live: data => live({ entry_id: "e", online: true, current_data: data, read_errors: {}, cover_motion: instance.cover_motion, auth_stats: {}, rev: instance.rev }),
    writes: () => calls.filter(c => c.type === "sterbox/write_value").map(c => [c.query, c.value]),
  };
}

/** Wypełnia formularz i zwraca to, co panel zapisałby w konfiguracji. */
async function build(fields) {
  const ctx = await openPanel([]);
  ctx.panel._startAdd();
  Object.assign(ctx.panel._editVar, fields);
  return { result: ctx.panel._buildVar(), error: ctx.panel._error };
}

module.exports = { COVER, build, openPanel };
