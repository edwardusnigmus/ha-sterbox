// Pole liczbowe w tabeli: wysyłka tylko po Enter lub ✓ (1.1.6).
const test = require("node:test");
const assert = require("node:assert/strict");
const { COVER, openPanel } = require("./helpers");

const NUMBER = {
  name: "Nastawa", circuit: "sca", query: "t_zad", entity_type: "number",
  number_mode: "slider", min: 5, max: 30, step: 0.5, priority: "high", group: "",
};
const field = ctx => ctx.root.querySelector("[data-number-input]");

function type(ctx, text) {
  const el = field(ctx);
  el.focus();
  el.value = text;
  el.dispatchEvent(new ctx.window.Event("input", { bubbles: true }));
  return el;
}
async function press(ctx, key) {
  field(ctx).dispatchEvent(new ctx.window.KeyboardEvent("keydown", { key, bubbles: true }));
  await ctx.tick();
}

test("kliknięcie i wyjście z pola nic nie wysyła", async () => {
  const ctx = await openPanel([NUMBER]);
  assert.equal(field(ctx).value, "");
  field(ctx).focus();
  field(ctx).blur();
  await ctx.tick();
  assert.deepEqual(ctx.writes(), []);
});

test("wpisanie bez zatwierdzenia nic nie wysyła i nie ginie", async () => {
  const ctx = await openPanel([NUMBER, COVER]);
  type(ctx, "21.5").blur();
  ctx.live({ Roleta_state_dn: 1 });
  ctx.panel._render();
  await ctx.tick();
  assert.deepEqual(ctx.writes(), []);
  assert.equal(field(ctx).value, "21.5");
});

test("Enter wysyła raz", async () => {
  const ctx = await openPanel([NUMBER]);
  const el = type(ctx, "21.5");
  await press(ctx, "Enter");
  el.blur();
  field(ctx).focus();
  field(ctx).blur();
  await ctx.tick();
  assert.deepEqual(ctx.writes(), [["t_zad", 21.5]]);
  assert.equal(field(ctx).value, "");
  assert.equal(field(ctx).placeholder, "21.5");
});

test("przycisk ✓ wysyła raz, także przy podwójnym kliknięciu", async () => {
  const ctx = await openPanel([NUMBER]);
  type(ctx, "10");
  const button = ctx.root.querySelector("[data-number-send]");
  button.click();
  button.click();
  await ctx.tick();
  assert.deepEqual(ctx.writes(), [["t_zad", 10]]);
});

test("puste pole i Enter lub ✓ nic nie wysyła", async () => {
  const ctx = await openPanel([NUMBER]);
  await press(ctx, "Enter");
  ctx.root.querySelector("[data-number-send]").click();
  await ctx.tick();
  assert.deepEqual(ctx.writes(), []);
});

test("wartość spoza zakresu nie wychodzi, poprawiona wychodzi", async () => {
  const ctx = await openPanel([NUMBER]);
  for (const value of ["4", "31"]) {
    type(ctx, value);
    await press(ctx, "Enter");
    assert.match(ctx.panel._error, /poza zakresem/);
  }
  assert.deepEqual(ctx.writes(), []);
  type(ctx, "30");
  await press(ctx, "Enter");
  assert.deepEqual(ctx.writes(), [["t_zad", 30]]);
  assert.equal(ctx.panel._error, "");
});

test("tryb pola bez zakresu przyjmuje każdą liczbę, także 0 i ujemne", async () => {
  const ctx = await openPanel([{ ...NUMBER, number_mode: "box", min: undefined, max: undefined }]);
  for (const value of ["500", "-7", "0"]) {
    type(ctx, value);
    await press(ctx, "Enter");
  }
  assert.deepEqual(ctx.writes().map(w => w[1]), [500, -7, 0]);
});

test("Esc czyści pole", async () => {
  const ctx = await openPanel([NUMBER]);
  type(ctx, "12");
  await press(ctx, "Escape");
  ctx.panel._render();
  assert.equal(field(ctx).value, "");
  assert.deepEqual(ctx.writes(), []);
});

test("po błędzie zapisu wpisana wartość zostaje", async () => {
  const ctx = await openPanel([NUMBER], { ok: false, unconfirmed: true });
  type(ctx, "12");
  await press(ctx, "Enter");
  assert.equal(field(ctx).value, "12");
  assert.match(ctx.panel._error, /Brak odpowiedzi/);
});
