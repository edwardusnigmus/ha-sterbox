"""Stałe identyfikatory zmiennych i przejście z wersji 1.1.x (1.2.0)."""
import asyncio

import pytest
from helpers import COVER, ROLETA, setup
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from test_zapis import call

ZMIENNE = [
    COVER,
    {"name": "Temp", "circuit": "gca", "query": "T Salon", "entity_type": "sensor"},
    {"name": "Okno", "circuit": "gcd", "query": "okno", "entity_type": "binary_sensor"},
    {"name": "Lampa", "circuit": "scd", "query": "lampa", "entity_type": "switch"},
    {"name": "Wentylator", "circuit": "scd", "query": "went", "entity_type": "switch_fb",
     "feedback_query": "went_fb"},
    {"name": "Brama", "circuit": "scd", "query": "brama", "entity_type": "button"},
    {"name": "Nastawa", "circuit": "sca", "query": "nast", "entity_type": "number"},
]
# unique_id zapisane przez 1.1.x: obwód + zmienna małymi literami, spacja jako _
STARE = {
    "cover": "scd_r_up", "sensor": "gca_t_salon", "binary_sensor": "gcd_okno",
    "switch": ["scd_lampa", "scd_went"], "button": "scd_brama", "number": "sca_nast",
}


@pytest.fixture
async def ws(hass, hass_ws_client):
    client = None

    async def send(command, **data):
        nonlocal client
        client = client or await hass_ws_client(hass)
        await client.send_json_auto_id({"type": f"sterbox/{command}", **data})
        return await client.receive_json()
    return send


async def save(ws, entry, variables):
    rev = (await ws("get_instances"))["result"]["instances"][0]["rev"]
    result = await ws("update_vars", entry_id=entry.entry_id, rev=rev, vars=variables)
    assert result["success"], result
    return entry.options["vars"]


def registry_entries(hass, entry):
    return {e.id: (e.entity_id, e.unique_id)
            for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


def old_install(hass, sim, variables=ZMIENNE, unique_id=None, **extra):
    """Wpis i rejestr encji w takiej postaci, w jakiej zostawia je 1.1.x."""
    entry = MockConfigEntry(domain="sterbox", title="S", version=1, unique_id=unique_id, data={},
                            options={"name": "S", "host": sim.host, "password": sim.password,
                                     "interval_medium": 1, "vars": variables, **extra})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for platform, keys in STARE.items():
        for key in [keys] if isinstance(keys, str) else keys:
            registry.async_get_or_create(
                platform, "sterbox", f"sterbox_{entry.entry_id}_{key}", config_entry=entry,
                suggested_object_id=f"stara_{key}")
    return entry


async def test_przejscie_zachowuje_encje(hass, sim):
    entry = old_install(hass, sim)
    registry = er.async_get(hass)
    registry.async_update_entity("cover.stara_scd_r_up", new_entity_id="cover.moja",
                                 name="Moja nazwa")
    before = registry_entries(hass, entry)
    assert len(before) == 7
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    after = registry_entries(hass, entry)
    assert {k: v[0] for k, v in after.items()} == {k: v[0] for k, v in before.items()}
    assert entry.version == 2 and entry.unique_id == sim.host
    ids = [v["id"] for v in entry.options["vars"]]
    assert len(set(ids)) == 7
    assert {v[1] for v in after.values()} == {f"sterbox_{entry.entry_id}_{i}" for i in ids}
    assert registry.async_get("cover.moja").name == "Moja nazwa"
    assert hass.states.get("cover.moja").state == "closed"
    # reszta konfiguracji bez zmian
    assert [{k: v for k, v in var.items() if k != "id"} for var in entry.options["vars"]] == ZMIENNE

    for _ in range(2):  # kolejne starty niczego nie ruszają
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert registry_entries(hass, entry) == after
        assert [v["id"] for v in entry.options["vars"]] == ids


@pytest.mark.parametrize("lost", ["registry", "entry"])
async def test_przerwane_przejscie(hass, sim, lost):
    """Zanik zasilania, gdy na dysk trafił tylko wpis albo tylko rejestr encji."""
    entry = old_install(hass, sim)
    entities = {v[0] for v in registry_entries(hass, entry).values()}
    legacy = {v[0]: v[1] for v in registry_entries(hass, entry).values()}
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.config_entries.async_unload(entry.entry_id)
    if lost == "registry":
        for entity_id, unique_id in legacy.items():
            er.async_get(hass).async_update_entity(entity_id, new_unique_id=unique_id)
    else:
        hass.config_entries.async_update_entry(
            entry, version=1, options={**entry.options, "vars": ZMIENNE})
    before = set(registry_entries(hass, entry))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    after = registry_entries(hass, entry)
    assert set(after) == before and {v[0] for v in after.values()} == entities


async def test_przejscie_dwa_sterowniki_i_powtorzony_adres(hass, sim):
    first = old_install(hass, sim)
    second = MockConfigEntry(domain="sterbox", title="S2", version=1, unique_id=None, data={},
                             options=dict(first.options))
    second.add_to_hass(hass)
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert first.state is second.state is ConfigEntryState.LOADED
    # ten sam adres może mieć tylko jeden wpis
    assert sorted([first.unique_id or "", second.unique_id or ""]) == ["", sim.host]
    assert len(registry_entries(hass, first)) == len(registry_entries(hass, second)) == 7


async def test_po_przejsciu_nie_da_sie_dodac_drugi_raz(hass, sim):
    entry = old_install(hass, sim)
    await hass.config_entries.async_setup(entry.entry_id)
    flow = await hass.config_entries.flow.async_init("sterbox", context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": "Drugi", "host": sim.host, "password": sim.password})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_nowszy_format_nie_jest_ruszany(hass, sim):
    entry = MockConfigEntry(domain="sterbox", version=3, options={"host": sim.host, "vars": []})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_zmiana_zmiennej_gora_i_nazwy(hass, sim, ws):
    entry = await setup(hass, sim, [COVER])
    before = registry_entries(hass, entry)
    var = entry.options["vars"][0]
    await save(ws, entry, [{**var, "up": "nowa_gora", "name": "Inna", "state_dn": "r_kd"}])
    assert registry_entries(hass, entry) == before
    await call(hass, "cover", "open_cover", ROLETA)
    assert sim.writes == [("nowa_gora", "2")]


async def test_zamiana_zmiennych_miedzy_roletami(hass, sim, ws):
    """Numer decyduje, nawet gdy dwie rolety wymienią się obwodami."""
    a, b = COVER, {**COVER, "name": "B", "up": "b_up", "down": "b_dn"}
    entry = await setup(hass, sim, [a, b])
    before = registry_entries(hass, entry)
    va, vb = entry.options["vars"]
    await save(ws, entry, [{**va, "up": "b_up"}, {**vb, "up": "r_up"}])
    assert registry_entries(hass, entry) == before
    await call(hass, "cover", "open_cover", ROLETA)
    assert sim.writes == [("b_up", "2")]


async def test_zmiana_typu_usuwa_stara_encje(hass, sim, ws):
    entry = await setup(hass, sim, [ZMIENNE[3]])
    await save(ws, entry, [{**entry.options["vars"][0], "entity_type": "button"}])
    assert [v[0] for v in registry_entries(hass, entry).values()] == ["button.s_lampa"]


async def test_usunieta_i_dodana_ponownie(hass, sim, ws):
    entry = await setup(hass, sim, [COVER, ZMIENNE[1]])
    first = entry.options["vars"][0]["id"]
    kept = await save(ws, entry, entry.options["vars"][1:])
    again = await save(ws, entry, [*kept, COVER])
    assert again[1]["id"] != first


async def test_przywrocenie_kopii(hass, sim, ws):
    """Kopia z numerami, kopia z 1.1.x bez numerów i plik z innego sterownika."""
    entry = await setup(hass, sim, ZMIENNE)
    before = registry_entries(hass, entry)
    current = entry.options["vars"]
    foreign = [{**v, "id": f"{i:08x}"} for i, v in enumerate(ZMIENNE)]
    renamed = [{**v, "name": f"{v['name']} X"} for v in ZMIENNE]  # zgodny już tylko obwód
    for variables in (list(reversed(current)), ZMIENNE, foreign, renamed):
        await save(ws, entry, variables)
        assert registry_entries(hass, entry) == before


async def test_ta_sama_kopia_na_dwoch_sterownikach(hass, sim, ws):
    first = await setup(hass, sim, [COVER])
    second = MockConfigEntry(domain="sterbox", title="S2", version=2, data={}, options={
        **first.options, "name": "S2"})
    second.add_to_hass(hass)
    await hass.config_entries.async_setup(second.entry_id)
    assert first.options["vars"][0]["id"] == second.options["vars"][0]["id"]
    assert len(registry_entries(hass, first)) == len(registry_entries(hass, second)) == 1


async def test_powtorzony_i_bledny_numer(hass, sim, ws):
    entry = await setup(hass, sim, [COVER])
    var = entry.options["vars"][0]
    saved = await save(ws, entry, [
        var, {**ZMIENNE[1], "id": var["id"]}, {**ZMIENNE[2], "id": "../x"}, {**ZMIENNE[3], "id": 5}])
    ids = [v["id"] for v in saved]
    assert ids[0] == var["id"] and len(set(ids)) == 4 and all(len(i) == 8 for i in ids)
    assert len(registry_entries(hass, entry)) == 4


async def test_sam_priorytet_bez_numeru_nie_przeladowuje(hass, sim, ws):
    entry = await setup(hass, sim, [COVER])
    coordinator = entry.runtime_data
    await save(ws, entry, [{**COVER, "priority": "low"}])
    assert entry.runtime_data is coordinator


async def test_ten_sam_obwod_w_dwoch_zmiennych(hass, sim):
    second = {**ZMIENNE[5], "name": "Brama 2"}
    entry = old_install(hass, sim, [ZMIENNE[5], second])
    old = er.async_get(hass).async_get("button.stara_scd_brama").id
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entries = registry_entries(hass, entry)
    assert len(entries) == 2 and entries[old][0] == "button.stara_scd_brama"


async def test_stan_przelacznika_przetrwa_zmiane_zmiennej(hass, sim, ws):
    entry = await setup(hass, sim, [ZMIENNE[3]])
    await call(hass, "switch", "turn_on", "switch.s_lampa")
    await save(ws, entry, [{**entry.options["vars"][0], "query": "lampa2"}])
    await asyncio.sleep(0)
    assert hass.states.get("switch.s_lampa").state == "on"


async def test_nowy_sterownik_z_kreatora(hass, sim, ws):
    flow = await hass.config_entries.flow.async_init("sterbox", context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": "Nowy", "host": sim.host, "password": sim.password})
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.version == 2
    saved = await save(ws, entry, [COVER])
    assert len(saved[0]["id"]) == 8
    assert len(registry_entries(hass, entry)) == 1
