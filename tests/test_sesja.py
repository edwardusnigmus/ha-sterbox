"""Polecenie po wygaśnięciu sesji (1.1.7)."""
import asyncio

import pytest
from helpers import COVER, ROLETA, TEMP, setup
from homeassistant.exceptions import HomeAssistantError
from test_zapis import ENCJE, POLECENIA, call

# Rzadki odczyt, żeby to polecenie pierwsze trafiło na wygasłą sesję
WOLNO = {"interval_high": 60, "interval_medium": 60, "interval_low": 60}


@pytest.fixture(params=["empty", "drop"])
def unauth(sim, request):
    sim.unauth_mode = request.param


@pytest.mark.parametrize("domain,service,entity_id,data,expected", POLECENIA)
async def test_wygasla_sesja_polecenie_wykonane_raz(
    hass, sim, unauth, domain, service, entity_id, data, expected
):
    entry = await setup(hass, sim, ENCJE, **WOLNO)
    logins = sim.count("login")
    sim.logged_in = False
    await call(hass, domain, service, entity_id, data)
    assert sim.writes == [expected]
    assert sim.count("login") == logins + 1
    assert entry.runtime_data.auth_stats["last_auth_reason"] == "Wygaśnięcie sesji"


async def test_wygasla_sesja_przy_ciaglym_odczycie(hass, sim, unauth):
    """Odczyt loguje się równolegle: polecenie wychodzi najwyżej raz."""
    await setup(hass, sim, ENCJE)
    done = 0
    for _ in range(12):
        sim.logged_in = False
        await asyncio.sleep(0.13)
        try:
            await call(hass, "cover", "open_cover", ROLETA)
            done += 1
            assert len(sim.writes) == 1
        except HomeAssistantError:
            assert len(sim.writes) <= 1
        sim.writes.clear()
    assert done >= 10


async def test_wykonane_bez_odpowiedzi_nie_jest_ponawiane(hass, sim):
    await setup(hass, sim, ENCJE, **WOLNO)
    sim.write_mode = "drop"
    reads = sim.count("read")
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "cover", "open_cover", ROLETA)
    assert err.value.translation_key == "write_unconfirmed"
    assert sim.writes == [("r_up", "2")]
    assert sim.count("read") == reads + 1  # odczyt kontrolny


async def test_odczyt_kontrolny_bez_rozstrzygniecia_nie_ponawia(hass, sim):
    await setup(hass, sim, ENCJE, **WOLNO)
    sim.write_mode, sim.probe_mode = "drop", "hang"
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "cover", "open_cover", ROLETA)
    assert err.value.translation_key == "write_unconfirmed"
    assert sim.writes == [("r_up", "2")]


async def test_ponowione_bez_odpowiedzi_konczy_sie_bledem(hass, sim, unauth):
    """Wygasła sesja, a ponowione polecenie zerwane: dalej bez kolejnej próby."""
    await setup(hass, sim, ENCJE, **WOLNO)
    sim.logged_in, sim.write_mode = False, "drop"
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "cover", "open_cover", ROLETA)
    assert err.value.translation_key == "write_unconfirmed"
    assert sim.writes == [("r_up", "2")]


async def test_zmienione_haslo(hass, sim, unauth):
    await setup(hass, sim, ENCJE, **WOLNO)
    sim.logged_in, sim.password = False, "inne"
    async with asyncio.timeout(5):
        with pytest.raises(HomeAssistantError):
            await call(hass, "cover", "open_cover", ROLETA)
    assert sim.writes == []


async def test_stop_odwoluje_ponowienie(hass, sim, unauth):
    await setup(hass, sim, ENCJE, **WOLNO)
    sim.logged_in, sim.login_delay = False, 0.4
    opening = hass.async_create_task(call(hass, "cover", "open_cover", ROLETA))
    await asyncio.sleep(0.15)
    await call(hass, "cover", "stop_cover", ROLETA)
    await opening
    assert sim.writes == [("r_s", "2")]


async def test_zwykle_polecenie_bez_dodatkowych_zapytan(hass, sim):
    await setup(hass, sim, ENCJE, **WOLNO)
    before = len(sim.log)
    await call(hass, "cover", "open_cover", ROLETA)
    assert len(sim.log) == before + 1


async def test_odczyt_po_zerwaniu_przez_wygasla_sesje(hass, sim, unauth):
    """Wygaśnięcie sesji nadal nie jest widoczne w stanie encji."""
    await setup(hass, sim, [COVER, TEMP])
    sim.logged_in = False
    for _ in range(30):
        assert hass.states.get(ROLETA).state == "closed"
        await asyncio.sleep(0.1)
