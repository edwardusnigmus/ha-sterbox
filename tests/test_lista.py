"""Ochrona listy zmiennych przed zapisem ze starego stanu (1.1.9)."""
import asyncio

import pytest
from helpers import COVER, TEMP, setup
from homeassistant.helpers import entity_registry as er


def roleta(i):
    return {**COVER, "name": f"R{i}", "up": f"u{i}", "down": f"d{i}"}


@pytest.fixture
async def ws(hass, hass_ws_client):
    client = None

    async def send(command, **data):
        # Połączenie dopiero przy pierwszym użyciu, czyli po starcie integracji
        nonlocal client
        client = client or await hass_ws_client(hass)
        await client.send_json_auto_id({"type": f"sterbox/{command}", **data})
        return await client.receive_json()
    return send


async def instance(ws):
    return (await ws("get_instances"))["result"]["instances"][0]


def names(entry):
    return [v["name"] for v in entry.options["vars"]]


def entities(hass, entry):
    return len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id))


async def test_dwie_karty(hass, sim, ws):
    await setup(hass, sim, [roleta(0)])
    entry = hass.config_entries.async_entries("sterbox")[0]
    rev = (await instance(ws))["rev"]  # obie karty wczytały to samo
    first = await ws("update_vars", entry_id=entry.entry_id, rev=rev,
                     vars=[roleta(0), roleta(1), roleta(2)])
    assert first["success"] and first["result"]["reloaded"]
    second = await ws("update_vars", entry_id=entry.entry_id, rev=rev, vars=[roleta(0), roleta(9)])
    assert second["success"] is False and second["error"]["code"] == "stale"
    assert names(entry) == ["R0", "R1", "R2"]
    assert entities(hass, entry) == 3
    # numer z odpowiedzi pozwala zapisywać dalej bez ponownego pobierania
    third = await ws("update_vars", entry_id=entry.entry_id, rev=first["result"]["rev"],
                     vars=[roleta(0), roleta(1)])
    assert third["success"]
    assert names(entry) == ["R0", "R1"]


@pytest.mark.parametrize("command", ["update_vars", "update_groups"])
async def test_stary_panel_bez_numeru(hass, sim, ws, command):
    entry = await setup(hass, sim, [roleta(0)])
    result = await ws(command, entry_id=entry.entry_id, vars=[],
                      **({"groups": []} if command == "update_groups" else {}))
    assert result["error"]["code"] == "stale"
    assert "odśwież stronę" in result["error"]["message"]
    assert names(entry) == ["R0"]


async def test_grupy_i_zmienne_razem_bez_przeladowania(hass, sim, ws):
    entry = await setup(hass, sim, [roleta(0)])
    coordinator = entry.runtime_data
    rev = (await instance(ws))["rev"]
    result = await ws("update_groups", entry_id=entry.entry_id, rev=rev, groups=["G"],
                      vars=[{**roleta(0), "group": "G"}])
    assert result["result"]["reloaded"] is False
    assert entry.runtime_data is coordinator
    assert entry.options["groups"] == ["G"] and entry.options["vars"][0]["group"] == "G"
    stale = await ws("update_groups", entry_id=entry.entry_id, rev=rev, groups=[])
    assert stale["error"]["code"] == "stale"
    assert entry.options["groups"] == ["G"]


async def test_zmiana_ustawien_urzadzenia_nie_zmienia_numeru(hass, sim, ws):
    entry = await setup(hass, sim, [roleta(0)])
    rev = (await instance(ws))["rev"]
    await ws("update_device", entry_id=entry.entry_id, name="Inna", host=sim.host,
             password=sim.password, interval_high=2, interval_medium=5, interval_low=10)
    assert (await instance(ws))["rev"] == rev


async def test_okno_opcji_nie_kasuje_nowych_rolet(hass, sim, ws):
    entry = await setup(hass, sim, [roleta(0)])
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await ws("update_vars", entry_id=entry.entry_id, rev=(await instance(ws))["rev"],
             vars=[roleta(0), roleta(1), roleta(2)])
    await hass.config_entries.options.async_configure(flow["flow_id"], {
        "name": "S", "interval_high": 3, "interval_medium": 5, "interval_low": 10,
        "rest_delay": 0.1})
    await hass.async_block_till_done()
    assert names(entry) == ["R0", "R1", "R2"]
    assert entry.options["interval_high"] == 3
    assert entities(hass, entry) == 3


async def test_zmiana_konfiguracji_w_trakcie_dodawania(hass, sim, ws):
    entry = await setup(hass, sim, [roleta(0)])
    flow = await entry.start_reconfigure_flow(hass)
    sim.login_delay = 0.5
    saving = hass.async_create_task(hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": sim.host, "password": sim.password}))
    await asyncio.sleep(0.1)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "vars": [roleta(0), roleta(1)]})
    assert (await saving)["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert names(entry) == ["R0", "R1"]


async def test_inne_karty_dostaja_nowy_numer(hass, hass_ws_client, sim, ws):
    entry = await setup(hass, sim, [roleta(0), TEMP])
    other = await hass_ws_client(hass)
    await other.send_json_auto_id({"type": "sterbox/subscribe"})
    await other.receive_json()
    before = (await other.receive_json())["event"]["rev"]
    result = await ws("update_vars", entry_id=entry.entry_id, rev=before,
                      vars=[{**roleta(0), "group": "G"}, TEMP])
    async with asyncio.timeout(3):
        while (await other.receive_json())["event"]["rev"] != result["result"]["rev"]:
            pass
