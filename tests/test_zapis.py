"""Polecenie wysyłane dokładnie raz (1.1.2)."""
import asyncio

import pytest
from helpers import COVER, ROLETA, setup
from homeassistant.exceptions import HomeAssistantError

ENCJE = [
    COVER,
    {"name": "Przycisk", "circuit": "scd", "query": "p1", "entity_type": "button", "button_value": 2},
    {"name": "Swiatlo", "circuit": "scd", "query": "s1", "entity_type": "switch"},
    {"name": "Nastawa", "circuit": "sca", "query": "n1", "entity_type": "number", "min": 0, "max": 50},
]
POLECENIA = [
    ("cover", "open_cover", ROLETA, {}, ("r_up", "2")),
    ("cover", "close_cover", ROLETA, {}, ("r_dn", "2")),
    ("cover", "stop_cover", ROLETA, {}, ("r_s", "2")),
    ("button", "press", "button.s_przycisk", {}, ("p1", "2")),
    ("switch", "turn_on", "switch.s_swiatlo", {}, ("s1", "1")),
    ("number", "set_value", "number.s_nastawa", {"value": 21.5}, ("n1", "21,5")),
]


async def call(hass, domain, service, entity_id, data=None):
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **(data or {})}, blocking=True)


@pytest.mark.parametrize("domain,service,entity_id,data,expected", POLECENIA)
@pytest.mark.parametrize("failure", ["drop", "hang"])
async def test_brak_odpowiedzi_jeden_zapis(
    hass, sim, failure, domain, service, entity_id, data, expected
):
    await setup(hass, sim, ENCJE)
    await asyncio.sleep(1.2)  # połączenie używane już wcześniej przez odczyt
    sim.write_mode = failure
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, domain, service, entity_id, data)
    await asyncio.sleep(1.5)
    assert sim.writes == [expected]
    assert err.value.translation_key == "write_unconfirmed"


async def test_poprawny_zapis(hass, sim):
    await setup(hass, sim, ENCJE)
    for domain, service, entity_id, data, _ in POLECENIA:
        await call(hass, domain, service, entity_id, data)
    assert sim.writes == [p[4] for p in POLECENIA]


async def test_po_braku_odpowiedzi_kolejne_polecenie_dziala(hass, sim):
    await setup(hass, sim, ENCJE)
    sim.write_mode = "drop"
    with pytest.raises(HomeAssistantError):
        await call(hass, "cover", "close_cover", ROLETA)
    sim.write_mode = "ok"
    await call(hass, "cover", "stop_cover", ROLETA)
    assert sim.writes == [("r_dn", "2"), ("r_s", "2")]


async def test_nieznana_odpowiedz_nie_ponawia(hass, sim):
    """Treść zawierająca litery „er” to nie odpowiedź „er”."""
    await setup(hass, sim, ENCJE)
    sim.write_mode = "html"
    with pytest.raises(HomeAssistantError):
        await call(hass, "cover", "open_cover", ROLETA)
    assert sim.writes == [("r_up", "2")]


async def test_odrzucone_i_brak_polaczenia(hass, sim):
    await setup(hass, sim, ENCJE)
    sim.write_mode = "er"
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "cover", "open_cover", ROLETA)
    assert err.value.translation_key == "write_failed"
    await sim.stop()
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "cover", "open_cover", ROLETA)
    assert err.value.translation_key == "write_failed"
    assert sim.writes == []


async def test_panel_dostaje_informacje_o_braku_odpowiedzi(hass, hass_ws_client, sim):
    entry = await setup(hass, sim, ENCJE)
    client = await hass_ws_client(hass)
    results = []
    for mode in ("ok", "drop", "er"):
        sim.write_mode = mode
        await client.send_json_auto_id({
            "type": "sterbox/write_value", "entry_id": entry.entry_id,
            "circuit": "scd", "query": "r_up", "value": 2})
        results.append((await client.receive_json())["result"])
    assert results == [
        {"ok": True, "unconfirmed": False, "expired": False},
        {"ok": False, "unconfirmed": True, "expired": False},
        {"ok": False, "unconfirmed": False, "expired": False},
    ]
    assert len(sim.writes) == 2


async def test_stop_z_wartoscia_0(hass, sim):
    """Jedna zmienna: 1 = góra, 0 = stop."""
    await setup(hass, sim, [{**COVER, "stop": "r_up", "val_up": 1, "val_stop": 0}])
    await call(hass, "cover", "open_cover", ROLETA)
    await call(hass, "cover", "stop_cover", ROLETA)
    assert sim.writes == [("r_up", "1"), ("r_up", "0")]
