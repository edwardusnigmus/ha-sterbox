"""Czas ruchu rolety i kierunek z krańcówek (1.1.12)."""
import asyncio

import pytest
from helpers import COVER, ROLETA, setup
from test_zapis import call


@pytest.fixture
def cover(hass, sim):
    async def start(up=0, dn=0, **extra):
        sim.values.update(r_ku=up, r_kd=dn)
        return await setup(hass, sim, [{**COVER, "travel_time": 2, "priority": "high", **extra}])
    return start


def state(hass):
    return hass.states.get(ROLETA).state


async def wait(hass, expected, timeout=4):
    async with asyncio.timeout(timeout):
        while state(hass) != expected:
            await asyncio.sleep(0.02)


async def stays(hass, expected, seconds):
    for _ in range(int(seconds / 0.05)):
        assert state(hass) == expected
        await asyncio.sleep(0.05)


def motion(entry):
    return entry.runtime_data.cover_motion["Roleta"]


@pytest.mark.parametrize("command,moving,direction", [
    ("open_cover", "opening", "up"), ("close_cover", "closing", "down")])
async def test_zatrzymanie_na_scianie_w_polowie(hass, sim, cover, command, moving, direction):
    entry = await cover()
    await call(hass, "cover", command, ROLETA)
    await stays(hass, moving, 1.7)
    assert motion(entry) == {"moving": direction, "last": direction}
    await wait(hass, "open", 1)
    assert motion(entry) == {"moving": None, "last": direction}
    await asyncio.sleep(1)
    assert len(sim.writes) == 1  # po czasie ruchu nic nie wychodzi


async def test_otwieranie_z_dolu_pokazane_do_krancowki(hass, sim, cover):
    await cover(dn=1, travel_time=20)
    await call(hass, "cover", "open_cover", ROLETA)
    await stays(hass, "opening", 1.5)  # krańcówka dolna jeszcze 1
    sim.values["r_kd"] = 0
    await stays(hass, "opening", 1.5)
    sim.values["r_ku"] = 1
    await wait(hass, "open")


async def test_zamykanie_do_krancowki(hass, sim, cover):
    await cover(up=1, travel_time=20)
    await call(hass, "cover", "close_cover", ROLETA)
    sim.values["r_ku"] = 0
    await stays(hass, "closing", 1.5)
    sim.values["r_kd"] = 1
    await wait(hass, "closed")


@pytest.mark.parametrize("start,limit,moving,direction", [
    ({"dn": 1}, "r_kd", "opening", "up"), ({"up": 1}, "r_ku", "closing", "down")])
async def test_przycisk_na_scianie(hass, sim, cover, start, limit, moving, direction):
    entry = await cover(**start)
    sim.values[limit] = 0
    await wait(hass, moving)
    await wait(hass, "open")
    assert motion(entry) == {"moving": None, "last": direction}
    assert sim.writes == []


async def test_stop_tuz_po_ruszeniu(hass, sim, cover):
    """Zejście z krańcówki odczytane już po STOP nie oznacza nowego ruchu."""
    await cover(dn=1, travel_time=20)
    await call(hass, "cover", "open_cover", ROLETA)
    sim.values["r_kd"] = 0
    await call(hass, "cover", "stop_cover", ROLETA)
    await wait(hass, "open")
    await stays(hass, "open", 1.5)


async def test_zawrocenie_przed_odczytem(hass, sim, cover):
    await cover(dn=1, travel_time=20)
    await call(hass, "cover", "open_cover", ROLETA)
    sim.values["r_kd"] = 0
    await call(hass, "cover", "close_cover", ROLETA)
    await wait(hass, "closing")  # do odczytu HA widzi jeszcze krańcówkę dolną
    await stays(hass, "closing", 1.5)
    sim.values["r_kd"] = 1
    await wait(hass, "closed")


async def test_zamknij_zamknieta(hass, sim, cover):
    await cover(dn=1)
    await call(hass, "cover", "close_cover", ROLETA)
    await stays(hass, "closed", 2.5)


async def test_sygnaly_ruchu_maja_pierwszenstwo(hass, sim, cover):
    sim.values.update(fu=0, fd=0)
    entry = await cover(fb_up="fu", fb_dn="fd", travel_time=1)
    sim.values["fd"] = 1
    await wait(hass, "closing")
    await stays(hass, "closing", 2.5)  # dłużej niż czas ruchu
    sim.values["fd"] = 0
    await wait(hass, "open")
    assert motion(entry) == {"moving": None, "last": "down"}


async def test_zanik_kasuje_kierunek(hass, sim, cover):
    entry = await cover(travel_time=20)
    await call(hass, "cover", "open_cover", ROLETA)
    sim.mode = "reset"
    await wait(hass, "unavailable", 8)
    sim.values["r_kd"] = 0
    sim.mode = "ok"
    await wait(hass, "open", 12)
    assert motion(entry) == {"moving": None, "last": None}


async def test_bez_krancowek(hass, sim, cover):
    await cover(state_up="", state_dn="", travel_time=1)
    assert state(hass) == "unknown"
    await call(hass, "cover", "close_cover", ROLETA)
    assert state(hass) == "closing"
    await wait(hass, "unknown")


async def test_tylko_krancowka_gorna(hass, sim, cover):
    await cover(up=1, state_dn="")
    assert state(hass) == "open"


async def test_domyslny_czas_i_wylaczenie(hass, sim, cover):
    """Roleta zapisana przed 1.1.12 nie ma pola; po wyłączeniu nie zostaje timer."""
    from custom_components.sterbox import cover as module
    entry = await cover(travel_time=None)
    entity = hass.data["entity_components"]["cover"].get_entity(ROLETA)
    assert entity._travel_time == module.DEFAULT_TRAVEL_TIME == 60
    await call(hass, "cover", "open_cover", ROLETA)
    await hass.config_entries.async_unload(entry.entry_id)
    assert entity._cancel_timer is None
