// Stan i czas ruchu rolety w panelu (1.1.12).
const test = require("node:test");
const assert = require("node:assert/strict");
const { COVER, build, openPanel } = require("./helpers");

const LIMITS = { ...COVER, state_up: "ku", state_dn: "kd" };
const cell = ctx => ctx.root.querySelector("[data-vc]").textContent.replace(/\s+/g, " ").trim();

async function show(cover, up, dn, motion) {
  const ctx = await openPanel([cover]);
  ctx.instance.cover_motion = motion ? { Roleta: motion } : {};
  const data = {};
  if (up !== undefined) data.Roleta_state_up = up;
  if (dn !== undefined) data.Roleta_state_dn = dn;
  ctx.live(data);
  return cell(ctx);
}

const CASES = [
  [1, 0, { moving: null, last: "up" }, "🔓 otwarta"],
  [0, 1, { moving: null, last: "down" }, "🔒 zamknięta"],
  [0, 0, { moving: null, last: "up" }, "◐ pośrodku, ostatnio w górę"],
  [0, 0, { moving: null, last: "down" }, "◐ pośrodku, ostatnio w dół"],
  [0, 0, undefined, "◐ pośrodku"],
  [0, 1, { moving: "up", last: "up" }, "⬆ otwieranie"],
  [0, 0, { moving: "down", last: "down" }, "⬇ zamykanie"],
  [undefined, 0, undefined, "🔓 niezamknięta"],
  [undefined, undefined, undefined, "❓ stan nieznany"],
];
for (const [up, dn, motion, expected] of CASES)
  test(`krańcówki ${up}/${dn}, ruch ${JSON.stringify(motion)}`, async () => {
    const text = await show(LIMITS, up, dn, motion);
    assert.ok(text.startsWith(`${expected} ▲`), text);
  });

test("czas ruchu: zapis, puste pole i zakres", async () => {
  for (const [value, expected] of [["30", 30], ["", 60], [undefined, 60], ["0", 1], ["9999", 600], ["12.4", 12]])
    assert.equal((await build({ ...COVER, travel_time: value })).result.travel_time, expected);
});

test("pole czasu znika przy komplecie sygnałów ruchu", async () => {
  const ctx = await openPanel([COVER]);
  ctx.panel._startEdit(0);
  const type = (id, value) => {
    const el = ctx.root.getElementById(id);
    el.value = value;
    el.dispatchEvent(new ctx.window.Event("input"));
  };
  const visible = () => ctx.root.getElementById("f-tt-box").style.display !== "none";
  assert.equal(ctx.root.getElementById("f-tt").value, "60"); // roleta sprzed 1.1.12
  assert.ok(visible());
  type("f-fbu", "a");
  assert.ok(visible());
  type("f-fbd", "b");
  assert.ok(!visible());
  type("f-fbu", " ");
  assert.ok(visible());
});
