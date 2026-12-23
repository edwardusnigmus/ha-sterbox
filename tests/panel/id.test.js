// Stały numer zmiennej przechodzi przez formularz i import (1.2.0).
const test = require("node:test");
const assert = require("node:assert/strict");
const { COVER, openPanel } = require("./helpers");

const A = { ...COVER, id: "aaaaaaaa", name: "A" };
const T = { id: "bbbbbbbb", name: "T", circuit: "gca", query: "t", entity_type: "sensor", priority: "low", group: "" };

test("edycja zachowuje numer każdego typu", async () => {
  for (const variable of [A, T]) {
    const ctx = await openPanel([variable]);
    ctx.panel._startEdit(0);
    ctx.panel._editVar.name = "Nowa";
    assert.equal(ctx.panel._buildVar().id, variable.id);
    assert.equal(ctx.panel._buildVar().name, "Nowa");
  }
});

test("nowa zmienna nie wymyśla numeru", async () => {
  const ctx = await openPanel([A]);
  ctx.panel._startAdd();
  Object.assign(ctx.panel._editVar, { ...COVER, name: "N" });
  assert.equal("id" in ctx.panel._buildVar(), false);
});

test("edycja zmiennej przemianowanej w innej karcie", async () => {
  const ctx = await openPanel([A, T]);
  ctx.panel._startEdit(1);
  ctx.panel._editVar.unit = "°C";
  ctx.instance.vars = [{ ...T, name: "T2" }, A];
  ctx.instance.rev += "x";
  await ctx.panel._saveEditVar();
  await ctx.panel._saveEditVar();
  assert.deepEqual(ctx.instance.vars.map(v => [v.id, v.name]), [["bbbbbbbb", "T"], ["aaaaaaaa", "A"]]);
});

test("dołączanie z pliku pomija zmienną przemianowaną od czasu eksportu", async () => {
  const ctx = await openPanel([{ ...A, name: "Nowa nazwa" }]);
  await ctx.panel._importVars({
    text: async () => JSON.stringify({ sterbox_vars_export: true, vars: [A, T] }) });
  assert.deepEqual(ctx.instance.vars.map(v => v.name), ["Nowa nazwa", "T"]);
});
