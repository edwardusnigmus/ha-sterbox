"""Kolejka poleceń: STOP, zastępowanie ruchów, spóźnione polecenia (1.1.3)."""
import asyncio

import pytest
from helpers import COVER, setup
from homeassistant.exceptions import HomeAssistantError


def roleta(i, **extra):
    return {**COVER, "name": f"R{i}", "up": f"u{i}", "down": f"d{i}", "stop": f"s{i}",
            "state_up": "", "state_dn": "r_kd", **extra}


SWIATLO = {"name": "Swiatlo", "circuit": "scd", "query": "sw", "entity_type": "switch"}


@pytest.fixture
def delay_limit(monkeypatch):
    """Limit 1 s zamiast 5 s."""
    from custom_components.sterbox import coordinator, write_queue
    monkeypatch.setattr(coordinator, "WRITE_MAX_DELAY", 1)
    monkeypatch.setattr(write_queue, "WRITE_MAX_DELAY", 1)


@pytest.fixture
def cover(hass):
    def start(action, *numbers):
        return hass.async_create_task(hass.services.async_call(
            "cover", f"{action}_cover",
            {"entity_id": [f"cover.s_r{i}" for i in numbers]}, blocking=True))
    return start


async def kolejno(cover, action, *numbers):
    """Osobne wywołania, bo HA nie gwarantuje kolejności encji w jednym."""
    tasks = []
    for i in numbers:
        tasks.append(cover(action, i))
        await asyncio.sleep(0.01)
    return tasks


def queries(sim):
    return [q for q, _ in sim.writes]


async def test_stop_przed_seria_24_rolet(hass, sim, cover):
    await setup(hass, sim, [roleta(i) for i in range(24)])
    sim.write_delay = 0.1
    closing = cover("close", *range(24))
    await asyncio.sleep(0.25)
    sent = len(sim.writes)
    number = queries(sim)[0][1:]  # roleta, która już jedzie
    await cover("stop", number)
    assert queries(sim)[sent] == f"s{number}"
    await closing
    assert sorted(queries(sim)) == sorted([f"d{i}" for i in range(24)] + [f"s{number}"])
    assert sim.max_active_writes == 1


async def test_stop_kasuje_czekajacy_ruch(hass, sim, cover):
    await setup(hass, sim, [roleta(0), roleta(1), roleta(2)])
    sim.write_delay = 0.2
    closing = await kolejno(cover, "close", 0, 1, 2)
    await cover("stop", 2)
    await asyncio.gather(*closing)  # zastąpione polecenie nie jest błędem
    assert queries(sim) == ["d0", "s2", "d1"]
    assert hass.states.get("cover.s_r2").state != "closing"


async def test_nowy_ruch_zastepuje_starszy(hass, sim, cover):
    await setup(hass, sim, [roleta(0), roleta(1)])
    sim.write_delay = 0.2
    tasks = [cover("close", 0), cover("close", 1)]
    await asyncio.sleep(0.05)
    tasks.append(cover("open", 1))
    await asyncio.gather(*tasks)
    assert queries(sim) == ["d0", "u1"]


async def test_stop_odwoluje_ruch_czekajacy_na_logowanie(hass, sim, cover):
    entry = await setup(hass, sim, [roleta(0, priority="low")], interval_low=60)
    entry.runtime_data._authenticated = False
    sim.login_delay = 0.4
    opening = cover("open", 0)
    await asyncio.sleep(0.1)
    await cover("stop", 0)
    await opening
    assert queries(sim) == ["s0"]


async def test_dluga_seria_nie_przepada(hass, sim, cover, delay_limit):
    """24 × 0,15 s = 3,6 s przy limicie 1 s."""
    await setup(hass, sim, [roleta(i) for i in range(24)])
    sim.write_delay = 0.15
    await cover("close", *range(24))
    assert len(sim.writes) == 24


async def test_zawieszony_sterownik_brak_spoznionych_ruchow(
    hass, sim, cover, delay_limit, monkeypatch
):
    from custom_components.sterbox import coordinator
    monkeypatch.setattr(coordinator, "DEFAULT_TIMEOUT", 3)
    await setup(hass, sim, [roleta(i) for i in range(4)])
    sim.write_mode = "hang"
    first = cover("close", 0)
    await asyncio.sleep(0.05)
    others = [cover("close", i) for i in (1, 2, 3)]
    results = await asyncio.gather(first, *others, return_exceptions=True)
    assert [r.translation_key for r in results] == ["write_unconfirmed"] + ["write_expired"] * 3
    sim.write_mode = "ok"
    await asyncio.sleep(2)
    assert queries(sim) == ["d0"]


async def test_wolne_logowanie_polecenie_przepada(hass, sim, cover, delay_limit, monkeypatch):
    from custom_components.sterbox import coordinator
    monkeypatch.setattr(coordinator, "DEFAULT_TIMEOUT", 5)
    entry = await setup(hass, sim, [roleta(0, priority="low")], interval_low=60)
    entry.runtime_data._authenticated = False
    sim.login_delay = 1.5
    with pytest.raises(HomeAssistantError) as err:
        await cover("open", 0)
    assert err.value.translation_key == "write_expired"
    await asyncio.sleep(1)
    assert sim.writes == []


async def test_stop_nie_przepada(hass, sim, cover, delay_limit, monkeypatch):
    from custom_components.sterbox import coordinator
    monkeypatch.setattr(coordinator, "DEFAULT_TIMEOUT", 5)
    entry = await setup(hass, sim, [roleta(0, priority="low")], interval_low=60)
    entry.runtime_data._timeout = coordinator.aiohttp.ClientTimeout(total=5)
    entry.runtime_data._authenticated = False
    sim.login_delay = 1.5
    await cover("stop", 0)
    assert queries(sim) == ["s0"]


async def test_swiatlo_nie_czeka_na_koniec_serii(hass, sim, cover):
    await setup(hass, sim, [*[roleta(i) for i in range(10)], SWIATLO])
    sim.write_delay = 0.1
    closing = cover("close", *range(10))
    await asyncio.sleep(0.05)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.s_swiatlo"}, blocking=True)
    assert queries(sim).index("sw") <= 2
    await closing


async def test_kolejnosc_zal_wyl_zachowana(hass, sim):
    await setup(hass, sim, [SWIATLO])
    sim.write_delay = 0.05
    await asyncio.gather(*[hass.services.async_call(
        "switch", s, {"entity_id": "switch.s_swiatlo"}, blocking=True)
        for s in ("turn_on", "turn_off", "turn_on")])
    assert [v for _, v in sim.writes] == ["1", "0", "1"]


async def test_przycisk_i_panel_stop_tez_ma_pierwszenstwo(hass, hass_ws_client, sim, cover):
    entry = await setup(hass, sim, [roleta(i) for i in range(5)])
    client = await hass_ws_client(hass)
    sim.write_delay = 0.2
    closing = await kolejno(cover, "close", *range(5))
    await client.send_json_auto_id({
        "type": "sterbox/write_value", "entry_id": entry.entry_id,
        "circuit": "scd", "query": "s4", "value": 2})
    assert (await client.receive_json())["result"]["ok"]
    await asyncio.gather(*closing)
    assert queries(sim) == ["d0", "s4", "d1", "d2", "d3"]


async def test_rozpoznanie_polecen(hass, sim):
    entry = await setup(hass, sim, [
        roleta(0),
        roleta(1, stop="wspolny"), roleta(2, stop="wspolny"),
        roleta(3, stop="u3", val_up=1, val_stop=0),  # jedna zmienna: 1 = góra, 0 = stop
        roleta(4, stop="u4"),                        # ten sam impuls: góra i stop
    ])
    classify = entry.runtime_data._classify
    assert classify("scd", "u0", 2) == ("move", {"u0"})
    assert classify("scd", "s0", 2) == ("stop", {"u0"})
    assert classify("scd", "wspolny", 2) == ("stop", {"u1", "u2"})
    assert classify("scd", "u3", 1) == ("move", {"u3"})
    assert classify("scd", "u3", 0) == ("stop", {"u3"})
    assert classify("scd", "u4", 2) == ("move", {"u4"})
    assert classify("scd", "inne", 1) == ("other", frozenset())
    assert classify("sca", "u0", 2) == ("other", frozenset())


async def test_wylaczenie_czysci_kolejke(hass, sim, cover):
    entry = await setup(hass, sim, [roleta(i) for i in range(6)])
    sim.write_delay = 0.3
    closing = cover("close", *range(6))
    await asyncio.sleep(0.1)
    await hass.config_entries.async_unload(entry.entry_id)
    async with asyncio.timeout(2):
        await asyncio.gather(closing, return_exceptions=True)
    count = len(sim.writes)
    await asyncio.sleep(1)
    assert len(sim.writes) == count == 1


async def test_wyjatek_nie_zatrzymuje_kolejki(hass, sim, cover, monkeypatch):
    entry = await setup(hass, sim, [roleta(0), roleta(1)])
    queue = entry.runtime_data._writes
    send = queue._send

    async def broken(cmd):
        if cmd.query == "d0":
            await asyncio.sleep(0.1)
            raise RuntimeError("test")
        return await send(cmd)

    monkeypatch.setattr(queue, "_send", broken)
    closing = cover("close", 0)
    await asyncio.sleep(0.02)
    async with asyncio.timeout(2):
        await cover("stop", 1)
        with pytest.raises(HomeAssistantError):
            await closing
    assert queries(sim) == ["s1"]
