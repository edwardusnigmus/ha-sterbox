// Wartość 0 w formularzu i przyciskach (1.1.5).
const test = require("node:test");
const assert = require("node:assert/strict");
const { COVER, build, openPanel } = require("./helpers");

for (const value of [0, 1, 2]) {
  test(`roleta zapisuje ${value}`, async () => {
    const text = String(value); // <select> oddaje tekst
    const { result } = await build({ ...COVER, val_up: text, val_down: text, val_stop: text });
    assert.deepEqual([result.val_up, result.val_down, result.val_stop], [value, value, value]);
  });

  test(`przyciski rolety wysyłają ${value}`, async () => {
    const ctx = await openPanel([{ ...COVER, val_up: value, val_down: value, val_stop: value }]);
    for (const query of ["u", "s", "d"]) {
      ctx.root.querySelector(`[data-write-q="${query}"]`).click();
      await ctx.tick();
    }
    assert.deepEqual(ctx.writes(), [["u", value], ["s", value], ["d", value]]);
  });
}

test("puste wartości rolety dają 1", async () => {
  const { result } = await build({ ...COVER, val_up: "", val_down: undefined, val_stop: null });
  assert.deepEqual([result.val_up, result.val_down, result.val_stop], [1, 1, 1]);
});

test("ponowna edycja rolety zachowuje 0", async () => {
  const ctx = await openPanel([{ ...COVER, val_stop: 0 }]);
  ctx.panel._startEdit(0);
  assert.equal(ctx.root.getElementById("f-cstp-v").value, "0");
  assert.equal(ctx.panel._buildVar().val_stop, 0);
});

const NUMBER = { name: "N", circuit: "sca", query: "n", entity_type: "number" };

test("liczba: zakres od -50 do 0", async () => {
  for (const number_mode of ["slider", "box"]) {
    const { result } = await build({ ...NUMBER, number_mode, min: "-50", max: "0", step: "1" });
    assert.deepEqual([result.min, result.max], [-50, 0]);
  }
});

test("liczba: puste pola suwaka dają 0–100", async () => {
  const { result } = await build({ ...NUMBER, number_mode: "slider", min: "", max: "", step: "" });
  assert.deepEqual([result.min, result.max, result.step], [0, 100, 1]);
});

test("liczba: maksimum musi być większe od minimum", async () => {
  const { result, error } = await build({ ...NUMBER, number_mode: "slider", min: "0", max: "0" });
  assert.equal(result, null);
  assert.match(error, /Maksimum/);
});

test("switch z potwierdzeniem: czas 0 i pusty", async () => {
  const fb = { name: "S", circuit: "scd", query: "s", entity_type: "switch_fb", feedback_query: "f" };
  assert.equal((await build({ ...fb, feedback_timeout: "0" })).result.feedback_timeout, 0);
  assert.equal((await build({ ...fb, feedback_timeout: "" })).result.feedback_timeout, 5);
  const ctx = await openPanel([{ ...fb, feedback_timeout: 0 }]);
  ctx.panel._startEdit(0);
  assert.equal(ctx.root.getElementById("f-fbt").value, "0");
});

test("przycisk zapisuje 0", async () => {
  const { result } = await build(
    { name: "P", circuit: "scd", query: "p", entity_type: "button", button_value: "0" });
  assert.equal(result.button_value, 0);
});
