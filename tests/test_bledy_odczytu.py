"""„er” i niepoprawne wartości zamiast starego stanu (1.1.4)."""
import asyncio

import pytest
from helpers import COVER, ROLETA, TEMP, setup

CZUJNIK = "sensor.s_temp"
SWIATLO = {"name": "Swiatlo", "circuit": "scd", "query": "sw", "entity_type": "switch_fb",
           "feedback_query": "sw_fb", "feedback_timeout": 0, "priority": "high"}


def state(hass, entity_id):
    return hass.states.get(entity_id).state


async def wait(hass, entity_id, expected, timeout=10):
    async with asyncio.timeout(timeout):
        while state(hass, entity_id) != expected:
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("bad,reason", [("er", "er"), ("", "invalid"), ("tekst", "invalid")])
async def test_stara_wartosc_znika_i_wraca(hass, sim, bad, reason):
    entry = await setup(hass, sim, [COVER, TEMP])
    assert state(hass, ROLETA) == "closed"
    sim.values.update(r_kd=bad)
    await wait(hass, ROLETA, "unknown")
    assert entry.runtime_data.read_errors == {"gcd?r_kd": reason}
    assert state(hass, CZUJNIK) == "21.5"  # reszta działa
    sim.values.update(r_kd=0, r_ku=1)
    await wait(hass, ROLETA, "open")
    assert entry.runtime_data.read_errors == {}


async def test_pojedyncze_er_niewidoczne(hass, sim):
    entry = await setup(hass, sim, [COVER, TEMP])
    sim.values["r_kd"] = "er"
    async with asyncio.timeout(5):
        while not entry.runtime_data._error_counters.get("Roleta_state_dn"):
            await asyncio.sleep(0.02)
    sim.values["r_kd"] = 1
    for _ in range(30):
        assert state(hass, ROLETA) == "closed"
        await asyncio.sleep(0.1)


async def test_blad_dolnej_krancowki_przy_gornej(hass, sim):
    """Górna krańcówka wystarcza, żeby wiedzieć, że roleta nie jest zamknięta."""
    await setup(hass, sim, [COVER, TEMP])
    sim.values.update(r_kd="er", r_ku=1)
    await wait(hass, ROLETA, "open")


async def test_czujnik_niedostepny(hass, sim):
    await setup(hass, sim, [COVER, TEMP])
    sim.values["t1"] = "er"
    await wait(hass, CZUJNIK, "unavailable", 15)
    assert state(hass, ROLETA) == "closed"


async def test_jedyna_zmienna_liczona_raz_na_cykl(hass, sim):
    """Ponowne logowanie w tym samym cyklu nie skraca drogi do 3 błędów."""
    entry = await setup(hass, sim, [{**TEMP, "priority": "high"}])
    sim.values["t1"] = "er"
    async with asyncio.timeout(5):
        while not (count := entry.runtime_data._error_counters.get("Temp")):
            await asyncio.sleep(0.02)
    assert count == 1
    await wait(hass, CZUJNIK, "unavailable")


async def test_switch_z_potwierdzeniem(hass, sim):
    sim.values["sw_fb"] = 1
    await setup(hass, sim, [SWIATLO, TEMP])
    assert state(hass, "switch.s_swiatlo") == "on"
    sim.values["sw_fb"] = "er"
    await wait(hass, "switch.s_swiatlo", "unknown")


async def test_wspolna_zmienna_znika_wszedzie(hass, sim):
    await setup(hass, sim, [COVER, TEMP, {
        "name": "Kd", "circuit": "gcd", "query": "r_kd", "entity_type": "binary_sensor",
        "priority": "low"}])
    assert state(hass, "binary_sensor.s_kd") == "on"
    sim.values["r_kd"] = "er"
    await wait(hass, "binary_sensor.s_kd", "unavailable")
    assert state(hass, ROLETA) == "unknown"


async def test_bledny_sygnal_ruchu_nie_psuje_stanu(hass, sim, caplog):
    """Jak ports17/ports18: zmienna nigdy nie zwróciła wartości."""
    entry = await setup(hass, sim, [{**COVER, "fb_up": "ports17", "fb_dn": "ports18"}])
    await asyncio.sleep(5)
    assert state(hass, ROLETA) == "closed"
    assert set(entry.runtime_data.read_errors) == {"gcd?ports17", "gcd?ports18"}
    assert sum("ports17" in r.getMessage() and r.levelname == "WARNING"
               for r in caplog.records) == 1


async def test_panel_dostaje_bledy_na_zywo(hass, hass_ws_client, sim):
    """Zdarzenie przychodzi także wtedy, gdy wartości się nie zmieniły."""
    await setup(hass, sim, [{**COVER, "fb_up": "ports17"}])
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sterbox/subscribe"})
    assert (await client.receive_json())["success"]
    async with asyncio.timeout(8):
        while True:
            event = (await client.receive_json())["event"]
            if event["read_errors"]:
                break
    assert event["read_errors"] == {"gcd?ports17": "er"}
    assert event["online"] is True
    await client.send_json_auto_id({"type": "sterbox/get_instances"})
    message = await client.receive_json()
    assert message["result"]["instances"][0]["read_errors"] == {"gcd?ports17": "er"}
    sim.mode = "reset"
    async with asyncio.timeout(10):
        while (event := (await client.receive_json())["event"])["online"]:
            pass
    assert event["read_errors"] == {}


@pytest.mark.parametrize("text,count,expected", [
    ("1`2", 2, ["1", "2"]),
    ("1`2`", 2, ["1", "2"]),
    ("`1`2", 2, ["1", "2"]),
    ("`1`2`", 2, ["1", "2"]),
    ("1`", 2, ["1", ""]),
    ("`2", 2, ["", "2"]),
    ("1``3", 3, ["1", "", "3"]),
    ("5", 1, ["5"]),
    ("", 1, [""]),
    ("", 2, None),
    ("1", 2, None),
    ("1`2`3", 2, None),
    ("`2`", 2, None),  # nie wiadomo, której wartości brakuje
])
def test_podzial_odpowiedzi(text, count, expected):
    from custom_components.sterbox.coordinator import SterboxCoordinator
    assert SterboxCoordinator._split_values(text, count) == expected


async def test_puste_odpowiedzi_przez_chwile_niewidoczne(hass, sim):
    """Sterownik chwilowo oddaje puste strony: to krótka przerwa, nie błąd zmiennych."""
    entry = await setup(hass, sim, [{**TEMP, "priority": "high"}])
    good, sim.password = sim.password, "chwilowo inne"
    sim.logged_in = False
    await asyncio.sleep(2)
    assert state(hass, CZUJNIK) == "21.5"
    sim.password = good
    await asyncio.sleep(2)
    assert state(hass, CZUJNIK) == "21.5"
    assert entry.runtime_data.read_errors == {}
