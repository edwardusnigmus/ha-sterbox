"""Start integracji nie blokuje pętli zdarzeń HA (1.2.1)."""
import json

from homeassistant import block_async_io
from homeassistant.setup import async_setup_component

from conftest import ROOT
from custom_components.sterbox import PANEL_FILE, PANEL_URL
from custom_components.sterbox.util import get_manifest_version


async def test_start_nie_blokuje_petli(hass, caplog, monkeypatch):
    """Detektor HA nie zgłasza odczytu pliku, a panel dostaje numer wersji."""
    get_manifest_version.cache_clear()
    # HA pomija w testach wykrywanie open(), więc trzeba je włączyć
    monkeypatch.setattr(block_async_io, "_IN_TESTS", False)
    block_async_io.enable()
    try:
        assert await async_setup_component(hass, "sterbox", {})
        await hass.async_block_till_done()
    finally:
        for call in block_async_io._BLOCKED_CALLS.calls:
            setattr(call.object, call.function, call.original_func)
        block_async_io._BLOCKED_CALLS.calls.clear()

    zgloszenia = [
        r.getMessage() for r in caplog.records
        if "blocking call" in r.getMessage() and "sterbox" in r.getMessage()
    ]
    assert zgloszenia == []

    wersja = json.loads(
        (ROOT / "custom_components/sterbox/manifest.json").read_text()
    )["version"]
    panel = hass.data["frontend_panels"]["sterbox"]
    assert panel.config["_panel_custom"]["module_url"] == f"{PANEL_URL}/{PANEL_FILE}?v={wersja}"
