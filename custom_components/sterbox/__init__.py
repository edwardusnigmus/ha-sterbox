"""Sterbox integration."""
from __future__ import annotations
import logging
import os

from homeassistant.components import panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import CONF_HOST, CONF_NAME, CONF_VARS, DOMAIN, PLATFORMS, SIGNAL_LIVE_UPDATE, VAR_ID
from .coordinator import SterboxConfigEntry, SterboxCoordinator
from .util import get_manifest_version
from .var_ids import (
    ids_complete, legacy_unique_id, migration_ids, var_platform, var_unique_id,
)

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PANEL_URL    = f"/{DOMAIN}_panel"
PANEL_FILE   = "sterbox-panel.js"
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "frontend")


def _get_config(entry: ConfigEntry) -> dict:
    return {**entry.data, **(entry.options or {})}


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """
    Rejestracja panelu i serwisu zgodnie z dokumentacją HA:
    - serwisy rejestrujemy w async_setup, nie async_setup_entry
    - panel rejestrujemy w async_setup, zależności (panel_custom, frontend)
      są już załadowane bo są w manifest.json dependencies
    """
    # Serwuj pliki frontend/
    await hass.http.async_register_static_paths([
        StaticPathConfig(PANEL_URL, FRONTEND_DIR, cache_headers=False)
    ])

    # Odczyt manifestu poza pętlą zdarzeń; wynik zostaje w pamięci dla reszty integracji
    version = await hass.async_add_executor_job(get_manifest_version)

    # Rejestruj panel boczny
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name="sterbox-panel",
        frontend_url_path=DOMAIN,
        sidebar_title="Sterbox",
        sidebar_icon="mdi:chip",
        module_url=f"{PANEL_URL}/{PANEL_FILE}?v={version}",
        embed_iframe=False,
        require_admin=True,
    )

    # Rejestruj WebSocket API
    from .websocket import async_setup as ws_setup
    ws_setup(hass)

    _LOGGER.info("Sterbox: panel + websocket registered")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """1 → 2 (integracja 1.2.0): stałe numery zmiennych i adres IP jako unique_id wpisu."""
    if entry.version > 2:
        return False
    if entry.version == 1:
        _ensure_var_ids(hass, entry)
        _relink_legacy_entities(hass, entry)
        updates: dict = {"version": 2}
        host = str(_get_config(entry).get(CONF_HOST, "")).strip()
        if host and entry.unique_id is None and not any(
            other.unique_id == host for other in hass.config_entries.async_entries(DOMAIN)
        ):
            updates["unique_id"] = host
        hass.config_entries.async_update_entry(entry, **updates)
        _LOGGER.info("Sterbox [%s]: przejście na stałe numery zmiennych gotowe", entry.title)
    return True


@callback
def _ensure_var_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Każda zmienna ma mieć własny numer, zanim powstaną encje."""
    # Zmienne są w opcjach; w danych tylko tuż po dodaniu sterownika
    source = "options" if CONF_VARS in entry.options else "data"
    stored = getattr(entry, source)
    variables = stored.get(CONF_VARS, [])
    if ids_complete(variables):
        return
    seen: set = set()
    unique = []
    for var in variables:  # powtórzony numer zostaje tylko przy pierwszej zmiennej
        var_id = var.get(VAR_ID)
        unique.append({**var, VAR_ID: None} if var_id in seen else var)
        seen.add(var_id)
    hass.config_entries.async_update_entry(
        entry, **{source: {**stored, CONF_VARS: migration_ids(entry.entry_id, unique)}})


@callback
def _relink_legacy_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """
    Przepina encje z unique_id sprzed 1.2.0 na nowe. entity_id, nazwa, obszar i historia
    zostają. Wołane przy każdym starcie: przerwane przejście dokończy się samo.
    """
    registry = er.async_get(hass)
    for var in _get_config(entry).get(CONF_VARS, []):
        platform = var_platform(var)
        if platform is None:
            continue
        old = registry.async_get_entity_id(
            platform, DOMAIN, legacy_unique_id(entry.entry_id, var))
        new_unique_id = var_unique_id(entry.entry_id, var)
        if old and not registry.async_get_entity_id(platform, DOMAIN, new_unique_id):
            registry.async_update_entity(old, new_unique_id=new_unique_id)
            _LOGGER.info("Sterbox: %s ma teraz stały identyfikator", old)


async def async_setup_entry(hass: HomeAssistant, entry: SterboxConfigEntry) -> bool:
    """Setup pojedynczej instancji Sterboxa."""
    _ensure_var_ids(hass, entry)
    _relink_legacy_entities(hass, entry)
    config = _get_config(entry)

    coordinator = SterboxCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    coordinator.start_reauth_task()
    entry.runtime_data = coordinator

    # Encje zmiennych usuniętych w panelu znikają z HA (bez „duchów” w rejestrze)
    _async_remove_stale_entities(hass, entry, config)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Panel na żywo: każda zmiana danych lub stanu online trafia do subskrybentów
    @callback
    def _notify_live() -> None:
        async_dispatcher_send(hass, SIGNAL_LIVE_UPDATE, entry.entry_id)

    entry.async_on_unload(coordinator.async_add_listener(_notify_live))
    _notify_live()
    # Brak update listenera: przeładowanie robi OptionsFlowWithReload (⚙️)
    # oraz websocket panelu — dokładnie raz i tylko gdy jest potrzebne.

    _LOGGER.info(
        "Sterbox [%s / %s] ready, %d vars",
        config.get(CONF_NAME), config.get(CONF_HOST),
        len(config.get(CONF_VARS, [])),
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SterboxConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_shutdown()
        async_dispatcher_send(hass, SIGNAL_LIVE_UPDATE, entry.entry_id)
    return unload_ok


@callback
def _async_remove_stale_entities(
    hass: HomeAssistant, entry: SterboxConfigEntry, config: dict
) -> None:
    """Usuwa z rejestru encje, których zmienne nie istnieją już w konfiguracji."""
    if CONF_VARS not in config:
        return  # brak listy zmiennych w ogóle — nic nie ruszamy
    # Platforma też się liczy: po zmianie typu (np. switch → przycisk) stara encja znika
    expected = {
        (var_platform(var), var_unique_id(entry.entry_id, var)) for var in config[CONF_VARS]
    }
    registry = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (reg_entry.domain, reg_entry.unique_id) not in expected:
            _LOGGER.info("Sterbox: usuwam nieistniejącą encję %s", reg_entry.entity_id)
            registry.async_remove(reg_entry.entity_id)

