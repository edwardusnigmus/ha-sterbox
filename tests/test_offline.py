"""Zanik i powrót sterownika (1.1.1)."""
import asyncio
import logging

import pytest
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from sim import Sim

COVER = {
    "name": "Roleta", "entity_type": "cover", "up": "r_up", "down": "r_dn", "stop": "r_s",
    "state_up": "r_ku", "state_dn": "r_kd", "val_up": 2, "val_down": 2, "val_stop": 2,
    "priority": "medium", "group": "",
}
TEMP = {
    "name": "Temp", "circuit": "gca", "query": "t1", "entity_type": "sensor",
    "priority": "low", "group": "",
}
BASE = {"r_ku": 0, "r_kd": 1, "t1": "21,5"}
ROLETA, CZUJNIK = "cover.s_roleta", "sensor.s_temp"


@pytest.fixture
async def sim():
    s = await Sim(BASE).start()
    yield s
    await s.stop()


async def setup(hass, sim, variables, **options):
    entry = MockConfigEntry(domain="sterbox", title="S", data={}, options={
        "name": "S", "host": sim.host, "password": sim.password, "interval_high": 1,
        "interval_medium": 1, "interval_low": 2, "rest_delay": 0, "vars": variables, **options})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def states(hass):
    return hass.states.get(ROLETA).state, hass.states.get(CZUJNIK).state


async def wait(hass, expected, timeout=12):
    async with asyncio.timeout(timeout):
        while states(hass) != expected:
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("failure", ["stop", "hang", "reset"])
async def test_zanik_i_powrot(hass, sim, failure):
    entry = await setup(hass, sim, [COVER, TEMP])
    assert states(hass) == ("closed", "21.5")

    await (sim.stop() if failure == "stop" else asyncio.sleep(0))
    sim.mode = failure if failure != "stop" else "ok"
    await wait(hass, ("unavailable", "unavailable"))

    # niedostępność nie miga między próbami
    seen = set()
    for _ in range(30):
        seen.add(states(hass))
        await asyncio.sleep(0.1)
    assert seen == {("unavailable", "unavailable")}

    # wartości po powrocie są nowe, a wszystkie priorytety czytane razem
    sim.values.update(r_ku=1, r_kd=0, t1="19,0")
    sim.mode = "ok"
    if failure == "stop":
        await sim.start()
    await wait(hass, ("open", "19.0"))
    await hass.config_entries.async_unload(entry.entry_id)


async def test_krotka_przerwa_niewidoczna(hass, sim):
    entry = await setup(hass, sim, [COVER, TEMP])
    sim.mode = "reset"
    seen = set()
    for i in range(50):
        if i == 15:
            sim.mode = "ok"
        seen.add(states(hass))
        await asyncio.sleep(0.1)
    assert seen == {("closed", "21.5")}
    assert entry.runtime_data._consecutive_failures == 0


async def test_wygasniecie_sesji_niewidoczne(hass, sim):
    await setup(hass, sim, [COVER, TEMP])
    sim.logged_in = False
    seen = set()
    for _ in range(40):
        seen.add(states(hass))
        await asyncio.sleep(0.1)
    assert seen == {("closed", "21.5")}
    assert sim.count("login") == 2


async def test_zla_nazwa_to_nie_zanik(hass, sim):
    """Sterownik odpowiada „er”, więc jest online; roleta ma stan nieznany."""
    await setup(hass, sim, [{**COVER, "state_up": "zla", "state_dn": "zla2"}])
    await asyncio.sleep(5)
    assert hass.states.get(ROLETA).state == "unknown"


async def test_zle_haslo_daje_niedostepnosc(hass, sim):
    await setup(hass, sim, [COVER, TEMP])
    sim.password = "zmienione"
    sim.logged_in = False
    await wait(hass, ("unavailable", "unavailable"))


async def test_start_bez_sterownika(hass, sim):
    await sim.stop()
    async with asyncio.timeout(4):
        await setup(hass, sim, [COVER, TEMP])
    assert hass.states.get(ROLETA).state == "unknown"
    await wait(hass, ("unavailable", "unavailable"))
    await sim.start()
    await wait(hass, ("closed", "21.5"))


async def test_polecenie_podczas_awarii_konczy_sie_bledem(hass, sim):
    await setup(hass, sim, [COVER, TEMP])
    sim.mode = "hang"
    async with asyncio.timeout(4):
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "cover", "open_cover", {"entity_id": ROLETA}, blocking=True)
    sim.mode = "ok"
    await asyncio.sleep(3)
    assert sim.writes == []


async def test_ruch_skasowany_po_zaniku(hass, sim):
    await setup(hass, sim, [COVER, TEMP])
    sim.values["r_kd"] = 0
    await wait(hass, ("open", "21.5"))
    await hass.services.async_call("cover", "close_cover", {"entity_id": ROLETA}, blocking=True)
    assert hass.states.get(ROLETA).state == "closing"
    sim.mode = "reset"
    await wait(hass, ("unavailable", "unavailable"))
    sim.mode = "ok"
    await wait(hass, ("open", "21.5"))


async def test_tolerancja_wydluza_czas(hass, sim):
    entry = await setup(hass, sim, [COVER], failure_threshold=30)
    assert entry.runtime_data.offline_after == 30


async def test_jedno_ostrzezenie_w_logu(hass, sim, caplog):
    await setup(hass, sim, [COVER, TEMP])
    caplog.clear()
    await sim.stop()
    await wait(hass, ("unavailable", "unavailable"))
    await asyncio.sleep(3)
    warnings = [r for r in caplog.records if r.name.endswith("sterbox.coordinator")
                and r.levelno >= logging.WARNING]
    assert len(warnings) <= 2, [r.getMessage() for r in warnings]


async def test_panel_nie_pokazuje_starych_wartosci(hass, hass_ws_client, sim):
    await setup(hass, sim, [COVER, TEMP])
    client = await hass_ws_client(hass)

    async def instance():
        await client.send_json_auto_id({"type": "sterbox/get_instances"})
        return (await client.receive_json())["result"]["instances"][0]

    assert (await instance())["current_data"]["Temp"] == 21.5
    sim.mode = "reset"
    await wait(hass, ("unavailable", "unavailable"))
    result = await instance()
    assert result["online"] is False and result["current_data"] == {}


async def test_przeladowanie_i_wylaczenie(hass, sim):
    entry = await setup(hass, sim, [COVER, TEMP])
    await hass.config_entries.async_reload(entry.entry_id)
    assert sim.writes == []
    await hass.config_entries.async_unload(entry.entry_id)
    count = len(sim.log)
    await asyncio.sleep(2.5)
    assert len(sim.log) == count
