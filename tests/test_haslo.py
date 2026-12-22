"""Złe hasło, błędna nazwa zmiennej i sprawdzanie hasła w kreatorze (1.1.8)."""
import asyncio

import pytest
from helpers import COVER, ROLETA, TEMP, setup
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from test_zapis import call


@pytest.fixture(params=["empty", "drop"])
def unauth(sim, request):
    sim.unauth_mode = request.param


async def wait(hass, expected, timeout=12):
    async with asyncio.timeout(timeout):
        while hass.states.get(ROLETA).state != expected:
            await asyncio.sleep(0.05)


def wrong_password(sim):
    good, sim.password, sim.logged_in = sim.password, "inne", False
    return good


async def test_zle_haslo_coraz_rzadsze_logowania(hass, sim, unauth, caplog):
    """W testach rytm 1 s zamiast 5 s: przerwy 1, 1, 1, 2, 4, 8…"""
    entry = await setup(hass, sim, [COVER, TEMP])
    wrong_password(sim)
    before, reads = sim.count("login"), sim.count("read")
    await asyncio.sleep(12)
    logins = sim.count("login") - before
    assert 4 <= logins <= 6
    # aiohttp może powtórzyć zerwany odczyt
    assert sim.count("read") - reads <= 2 * logins + 3
    assert hass.states.get(ROLETA).state == "unavailable"
    assert entry.runtime_data.auth_stats["login_rejected"] is True
    assert sum("check the password" in r.getMessage() and r.levelname == "WARNING"
               for r in caplog.records) == 1


def test_przerwy_miedzy_logowaniami(monkeypatch):
    from types import SimpleNamespace

    from custom_components.sterbox import coordinator
    monkeypatch.setattr(coordinator, "OFFLINE_RETRY_DELAY", 5)
    monkeypatch.setattr(coordinator.time, "monotonic", lambda: 0.0)
    fake = SimpleNamespace(_login_failures=0, host="h")
    delays = []
    for _ in range(11):
        coordinator.SterboxCoordinator._login_failed(fake)
        delays.append(fake._next_login)
    assert delays == [5, 5, 5, 10, 20, 40, 80, 160, 300, 300, 300]


async def test_powrot_po_poprawieniu_hasla(hass, sim, unauth):
    entry = await setup(hass, sim, [COVER, TEMP])
    good = wrong_password(sim)
    await wait(hass, "unavailable")
    sim.password = good
    await wait(hass, "closed")
    assert entry.runtime_data.auth_stats["login_rejected"] is False
    assert entry.runtime_data._login_failures == 0


async def test_polecenie_wymusza_logowanie(hass, sim, unauth):
    entry = await setup(hass, sim, [COVER], interval_medium=60)
    coordinator = entry.runtime_data
    coordinator._authenticated = sim.logged_in = False
    coordinator._next_login = coordinator_time() + 100
    await call(hass, "cover", "open_cover", ROLETA)
    assert sim.writes == [("r_up", "2")]
    assert coordinator._next_login == 0


def coordinator_time():
    from time import monotonic
    return monotonic()


async def test_polecenie_przy_zlym_hasle_to_odrzucenie(hass, sim, unauth):
    """Nic się nie wykonało, więc komunikat nie mówi „mogło się wykonać”."""
    await setup(hass, sim, [COVER], interval_medium=60)
    wrong_password(sim)
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "cover", "open_cover", ROLETA)
    assert err.value.translation_key == "write_failed"
    assert sim.writes == []


async def test_wylaczony_sterownik_nie_wydluza_przerw(hass, sim):
    entry = await setup(hass, sim, [COVER, TEMP])
    await sim.stop()
    await asyncio.sleep(8)
    assert entry.runtime_data._login_failures <= 1
    await sim.start()
    await wait(hass, "closed", 3)


async def test_bledna_nazwa_bez_logowania(hass, sim):
    await setup(hass, sim, [{**TEMP, "query": "literowka", "priority": "high"}, COVER])
    before = sim.count("login")
    await asyncio.sleep(5)
    assert sim.count("login") == before


async def test_odrzucone_polecenie_bez_logowania(hass, sim):
    await setup(hass, sim, [COVER])
    sim.write_mode = "er"
    before = sim.count("login")
    with pytest.raises(HomeAssistantError):
        await call(hass, "cover", "open_cover", ROLETA)
    assert sim.count("login") == before


async def test_bez_hasla_nie_loguje_sie(hass, sim):
    sim.password = ""
    await setup(hass, sim, [COVER, TEMP])
    assert hass.states.get(ROLETA).state == "closed"
    assert sim.count("login") == 0


async def add_device(hass, host, password):
    flow = await hass.config_entries.flow.async_init("sterbox", context={"source": "user"})
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"name": "Nowy", "host": host, "password": password})


async def test_kreator(hass, sim, unauth):
    """Złe hasło zostawia formularz otwarty; poprawione w nim działa."""
    result = await add_device(hass, sim.host, "zle")
    for password in ("", sim.password):
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "Nowy", "host": sim.host, "password": password})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_kreator_bez_autoryzacji_i_bez_polaczenia(hass, sim):
    host = sim.host
    sim.password = ""
    assert (await add_device(hass, host, ""))["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await sim.stop()
    result = await add_device(hass, "127.0.0.1:1", "x")
    assert result["errors"] == {"base": "cannot_connect"}


async def test_zmiana_konfiguracji_odrzuca_zle_haslo(hass, sim, unauth):
    entry = await setup(hass, sim, [COVER])
    flow = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": sim.host, "password": "zle"})
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.options["password"] == sim.password


async def test_test_polaczenia_w_panelu(hass, hass_ws_client, sim, unauth):
    entry = await setup(hass, sim, [COVER, TEMP], interval_high=60, interval_medium=60, interval_low=60)
    client = await hass_ws_client(hass)

    async def check():
        await client.send_json_auto_id(
            {"type": "sterbox/test_connection", "entry_id": entry.entry_id})
        return (await client.receive_json())["result"]

    sim.logged_in = False
    assert (await check())["ok"] is True
    wrong_password(sim)
    result = await check()
    assert result["ok"] is False and result["auth_ok"] is False
    assert "hasło" in result["error"]
