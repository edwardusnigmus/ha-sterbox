// Zapis ze starej listy nie kasuje zmian z innej karty (1.1.9).
const test = require("node:test");
const assert = require("node:assert/strict");
const { COVER, openPanel } = require("./helpers");

const roleta = (name, extra = {}) => ({ ...COVER, name, up: `u_${name}`, down: `d_${name}`, ...extra });
const names = ctx => ctx.instance.vars.map(v => v.name);

/** Zmiana zapisana w innej karcie, o której ta karta jeszcze nie wie. */
function elsewhere(ctx, vars) {
  ctx.instance.vars = vars;
  ctx.instance.rev += "x";
}

test("dodanie zmiennej po zmianie w innej karcie", async () => {
  const ctx = await openPanel([roleta("A")]);
  ctx.panel._startAdd();
  Object.assign(ctx.panel._editVar, roleta("C"));
  elsewhere(ctx, [roleta("A"), roleta("B")]);
  await ctx.panel._saveEditVar();
  assert.deepEqual(names(ctx), ["A", "B"]);
  assert.match(ctx.panel._error, /Nic nie zapisano/);
  assert.equal(ctx.panel._editVar.name, "C"); // formularz został
  await ctx.panel._saveEditVar();
  assert.deepEqual(names(ctx), ["A", "B", "C"]);
  assert.equal(ctx.panel._error, "");
  assert.equal(ctx.panel._editVar, null);
});

test("edycja trafia we właściwą zmienną, gdy lista się przesunęła", async () => {
  const ctx = await openPanel([roleta("A"), roleta("B")]);
  ctx.panel._startEdit(1);
  ctx.panel._editVar.stop = "nowy_stop";
  elsewhere(ctx, [roleta("Z"), roleta("A"), roleta("B")]);
  await ctx.panel._saveEditVar();
  await ctx.panel._saveEditVar();
  assert.deepEqual(names(ctx), ["Z", "A", "B"]);
  assert.deepEqual(ctx.instance.vars.map(v => v.stop), ["s", "s", "nowy_stop"]);
});

test("odświeżenie listy w trakcie edycji nie myli zmiennych", async () => {
  const ctx = await openPanel([roleta("A"), roleta("B")]);
  ctx.panel._startEdit(1);
  ctx.panel._editVar.name = "B2";
  elsewhere(ctx, [roleta("B"), roleta("A")]);
  await ctx.panel._load();
  await ctx.panel._saveEditVar();
  assert.deepEqual(names(ctx), ["B2", "A"]);
});

test("edytowana zmienna usunięta w innej karcie", async () => {
  const ctx = await openPanel([roleta("A"), roleta("B")]);
  ctx.panel._startEdit(1);
  elsewhere(ctx, [roleta("A")]);
  await ctx.panel._saveEditVar();
  assert.match(ctx.panel._error, /usunięta/);
  assert.deepEqual(names(ctx), ["A"]);
});

test("usuwanie ze starej listy nic nie usuwa", async () => {
  const ctx = await openPanel([roleta("A"), roleta("B")]);
  ctx.window.confirm = () => true;
  elsewhere(ctx, [roleta("N"), roleta("A"), roleta("B")]);
  await ctx.panel._deleteVar(0);
  assert.deepEqual(names(ctx), ["N", "A", "B"]);
  assert.match(ctx.panel._error, /Powtórz zmianę/);
  await ctx.panel._deleteVar(1);
  assert.deepEqual(names(ctx), ["N", "B"]);
});

test("import ze starej listy nie zastępuje zmiennych", async () => {
  const ctx = await openPanel([roleta("A")]);
  ctx.window.confirm = () => true;
  elsewhere(ctx, [roleta("A"), roleta("B")]);
  await ctx.panel._importVars({
    text: async () => JSON.stringify({ sterbox_vars_export: true, vars: [roleta("I")] }) });
  assert.deepEqual(names(ctx), ["A", "B"]);
});

test("grupy: stara lista odrzucona, aktualna zapisana razem ze zmiennymi", async () => {
  const ctx = await openPanel([roleta("A", { group: "G" })]);
  ctx.instance.groups = ["G"];
  await ctx.panel._load();
  elsewhere(ctx, [roleta("A", { group: "G" }), roleta("B", { group: "G" })]);
  await ctx.panel._saveGroups(["H"], { G: "H" });
  assert.deepEqual(ctx.instance.groups, ["G"]);
  await ctx.panel._saveGroups(["H"], { G: "H" });
  assert.deepEqual(ctx.instance.groups, ["H"]);
  assert.deepEqual(ctx.instance.vars.map(v => v.group), ["H", "H"]);
});

test("druga karta odświeża się sama, ale nie przy otwartym formularzu", async () => {
  const ctx = await openPanel([roleta("A")]);
  ctx.panel._startAdd();
  elsewhere(ctx, [roleta("A"), roleta("B")]);
  ctx.live({});
  await ctx.tick();
  assert.equal(ctx.panel._selected.vars.length, 1);
  assert.notEqual(ctx.panel._editVar, null);
  ctx.panel._cancelEdit();
  ctx.live({});
  await ctx.tick();
  assert.equal(ctx.panel._selected.vars.length, 2);
  const loads = ctx.calls.length;
  ctx.live({});
  await ctx.tick();
  assert.equal(ctx.calls.length, loads); // bez kolejnych pobrań
});

test("inny błąd zapisu nie gubi formularza", async () => {
  const ctx = await openPanel([roleta("A")]);
  ctx.panel._startAdd();
  Object.assign(ctx.panel._editVar, roleta("C"));
  const { callWS } = ctx.panel._hass;
  ctx.panel._hass.callWS = async () => { throw new Error("brak połączenia"); };
  await ctx.panel._saveEditVar();
  assert.equal(ctx.panel._editVar.name, "C");
  assert.match(ctx.panel._error, /brak połączenia/);
  ctx.panel._hass.callWS = callWS;
});
