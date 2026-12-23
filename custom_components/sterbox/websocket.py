"""WebSocket API dla panelu Sterbox.

Zasady przeładowania (od 1.0.6):
- integracja NIE ma update listenera, więc async_update_entry niczego nie przeładowuje,
- przeładowanie wykonuje się tu jawnie, raz, i tylko gdy zmiana tego wymaga,
- zmiany „lekkie” (priorytet, grupa, przerwa, tolerancja błędów) działają bez restartu.
Wszystkie komendy wymagają uprawnień administratora (zwracają hasło, sterują PLC).
"""
from __future__ import annotations
import hashlib
import json
import logging
from typing import Any
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from .util import get_manifest_version
from .var_ids import assign_ids
from .write_queue import WRITE_EXPIRED, WRITE_OK, WRITE_SUPERSEDED, WRITE_UNCONFIRMED
from .const import (
    CONF_FAILURE_THRESHOLD, CONF_GROUPS, CONF_HOST, CONF_INTERVAL_HIGH,
    CONF_INTERVAL_LOW, CONF_INTERVAL_MEDIUM, CONF_NAME, CONF_PASSWORD,
    CONF_REAUTH_INTERVAL, CONF_REST_DELAY, CONF_VARS,
    DEFAULT_FAILURE_THRESHOLD, DEFAULT_INTERVAL_HIGH, DEFAULT_INTERVAL_LOW,
    DEFAULT_INTERVAL_MEDIUM, DEFAULT_REAUTH_INTERVAL, DEFAULT_REST_DELAY, DOMAIN,
    SIGNAL_LIVE_UPDATE,
)

_LOGGER = logging.getLogger(__name__)

# Pola zmiennej, których zmiana NIE wymaga przeładowania encji
_LIVE_VAR_KEYS = {"priority", "group"}


@callback
def async_setup(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_get_instances)
    websocket_api.async_register_command(hass, ws_update_vars)
    websocket_api.async_register_command(hass, ws_update_device)
    websocket_api.async_register_command(hass, ws_test_connection)
    websocket_api.async_register_command(hass, ws_write_value)
    websocket_api.async_register_command(hass, ws_update_groups)
    websocket_api.async_register_command(hass, ws_subscribe)


# ── Pomocnicze ────────────────────────────────────────────────────────────────

def _coordinator(hass: HomeAssistant, entry_id: str):
    """Coordinator załadowanego wpisu (entry.runtime_data) albo None."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.state not in (
        ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS
    ):
        return None
    return getattr(entry, "runtime_data", None)


def _get_config(entry) -> dict:
    return {**entry.data, **(entry.options or {})}


def _get_auth_stats(hass: HomeAssistant, entry_id: str) -> dict:
    coordinator = _coordinator(hass, entry_id)
    return coordinator.auth_stats if coordinator else {}


def _get_read_errors(hass: HomeAssistant, entry_id: str) -> dict[str, str]:
    """Zmienne, których sterownik nie podaje (tylko gdy sam odpowiada)."""
    coordinator = _coordinator(hass, entry_id)
    if coordinator is None or not coordinator.last_update_success:
        return {}
    return dict(coordinator.read_errors)


def _get_cover_motion(hass: HomeAssistant, entry_id: str) -> dict[str, dict]:
    """Kierunek ruchu rolet, tak jak pokazują go encje."""
    coordinator = _coordinator(hass, entry_id)
    if coordinator is None or not coordinator.last_update_success:
        return {}
    return dict(coordinator.cover_motion)


def _get_current_data(hass: HomeAssistant, entry_id: str) -> dict:
    coordinator = _coordinator(hass, entry_id)
    if coordinator is None or coordinator.data is None:
        return {}
    if not coordinator.last_update_success:
        return {}  # sterownik nie odpowiada — panel nie pokazuje starych wartości
    return dict(coordinator.data)


def _get_online_status(hass: HomeAssistant, entry_id: str) -> bool:
    coordinator = _coordinator(hass, entry_id)
    if coordinator is None:
        return False
    if not coordinator.read_vars:
        return True
    return coordinator.last_update_success


def _structural(vars_list: list[dict]) -> list[dict]:
    """Zmienne bez pól „lekkich” — do wykrycia, czy encje trzeba odtworzyć."""
    return [
        {k: v for k, v in var.items() if k not in _LIVE_VAR_KEYS}
        for var in vars_list
    ]


def _list_rev(config: dict[str, Any]) -> str:
    """Skrót aktualnych zmiennych i grup. Zmienia się przy każdej ich zmianie."""
    content = json.dumps(
        [config.get(CONF_VARS, []), config.get(CONF_GROUPS, [])], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def _reject_stale(
    connection: websocket_api.ActiveConnection, msg: dict[str, Any], config: dict[str, Any]
) -> bool:
    """
    Panel zapisuje całą listę, więc zapis zrobiony ze starej listy skasowałby
    zmiany z innej karty. Brak „rev” = panel sprzed 1.1.9 otwarty przed aktualizacją.
    """
    if msg.get("rev") == _list_rev(config):
        return False
    connection.send_error(
        msg["id"], "stale",
        "Lista zmiennych zmieniła się w innej karcie lub oknie. "
        "Nic nie zapisano — odśwież stronę i powtórz zmianę.")
    return True


async def _save_lists(
    hass: HomeAssistant, entry: ConfigEntry, config: dict[str, Any],
    new_vars: list[dict], new_groups: list[str],
) -> dict[str, Any]:
    """Zapisuje zmienne i grupy razem; przeładowuje tylko, gdy trzeba odtworzyć encje."""
    old_vars = config.get(CONF_VARS, [])
    new_vars = assign_ids(new_vars, old_vars)
    # Przeładowanie tylko gdy zmieniło się coś poza priorytetem/grupą
    # (nowa/usunięta zmienna, obwód, typ, jednostka, ikona, krańcówki...)
    needs_reload = _structural(old_vars) != _structural(new_vars)
    options = {**config, CONF_VARS: new_vars, CONF_GROUPS: new_groups}
    hass.config_entries.async_update_entry(entry, options=options)

    if needs_reload:
        await hass.config_entries.async_reload(entry.entry_id)
    elif new_vars != old_vars and (coordinator := _coordinator(hass, entry.entry_id)):
        coordinator.update_vars(new_vars)
        await coordinator.async_request_refresh()
    # Inne otwarte karty wczytają nową listę
    async_dispatcher_send(hass, SIGNAL_LIVE_UPDATE, entry.entry_id)
    return {"success": True, "reloaded": needs_reload, "rev": _list_rev(options)}


# ── Get instances ─────────────────────────────────────────────────────────────

@websocket_api.require_admin
@websocket_api.websocket_command({"type": "sterbox/get_instances"})
@websocket_api.async_response
async def ws_get_instances(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    result = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        config = _get_config(entry)
        result.append({
            "entry_id":          entry.entry_id,
            "title":             entry.title,
            "state":             entry.state.value,
            "online":            _get_online_status(hass, entry.entry_id),
            "host":              config.get(CONF_HOST, ""),
            "name":              config.get(CONF_NAME, entry.title),
            "interval_high":     config.get(CONF_INTERVAL_HIGH,     DEFAULT_INTERVAL_HIGH),
            "interval_medium":   config.get(CONF_INTERVAL_MEDIUM,   DEFAULT_INTERVAL_MEDIUM),
            "interval_low":      config.get(CONF_INTERVAL_LOW,      DEFAULT_INTERVAL_LOW),
            "rest_delay":        config.get(CONF_REST_DELAY,        DEFAULT_REST_DELAY),
            "reauth_interval":   config.get(CONF_REAUTH_INTERVAL,   DEFAULT_REAUTH_INTERVAL),
            "failure_threshold": config.get(CONF_FAILURE_THRESHOLD, DEFAULT_FAILURE_THRESHOLD),
            "password":          config.get(CONF_PASSWORD, ""),
            "vars":              config.get(CONF_VARS, []),
            "groups":            config.get(CONF_GROUPS, []),
            "rev":               _list_rev(config),
            "current_data":      _get_current_data(hass, entry.entry_id),
            "read_errors":       _get_read_errors(hass, entry.entry_id),
            "cover_motion":      _get_cover_motion(hass, entry.entry_id),
            "auth_stats":        _get_auth_stats(hass, entry.entry_id),
            "version":           get_manifest_version(),
        })
    connection.send_result(msg["id"], {"instances": result})


# ── Update vars ───────────────────────────────────────────────────────────────

@websocket_api.require_admin
@websocket_api.websocket_command({
    "type": "sterbox/update_vars",
    vol.Required("entry_id"): str,
    vol.Required("vars"): list,
    vol.Optional("rev"): str,
})
@websocket_api.async_response
async def ws_update_vars(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    entry_id = msg["entry_id"]
    new_vars = msg["vars"]
    entry = hass.config_entries.async_get_entry(entry_id)
    if not entry:
        connection.send_error(msg["id"], "not_found", f"Entry {entry_id} not found")
        return

    config = _get_config(entry)
    if _reject_stale(connection, msg, config):
        return
    connection.send_result(msg["id"], await _save_lists(
        hass, entry, config, new_vars, config.get(CONF_GROUPS, [])))


# ── Update device ─────────────────────────────────────────────────────────────

@websocket_api.require_admin
@websocket_api.websocket_command({
    "type": "sterbox/update_device",
    vol.Required("entry_id"):          str,
    vol.Required("name"):              str,
    vol.Required("host"):              str,
    vol.Required("password"):          str,
    vol.Required("interval_high"):     int,
    vol.Required("interval_medium"):   int,
    vol.Required("interval_low"):      int,
    vol.Optional("rest_delay"):        vol.Coerce(float),
    vol.Optional("reauth_interval"):   int,
    vol.Optional("failure_threshold"): int,
})
@websocket_api.async_response
async def ws_update_device(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    entry_id = msg["entry_id"]
    entry = hass.config_entries.async_get_entry(entry_id)
    if not entry:
        connection.send_error(msg["id"], "not_found", f"Entry {entry_id} not found")
        return

    config = _get_config(entry)
    rest_delay        = msg.get("rest_delay",        config.get(CONF_REST_DELAY,        DEFAULT_REST_DELAY))
    reauth_interval   = msg.get("reauth_interval",   config.get(CONF_REAUTH_INTERVAL,   DEFAULT_REAUTH_INTERVAL))
    failure_threshold = msg.get("failure_threshold", config.get(CONF_FAILURE_THRESHOLD, DEFAULT_FAILURE_THRESHOLD))

    # Zmiany wymagające nowego coordinatora / nowych encji
    needs_reload = (
        config.get(CONF_NAME, entry.title) != msg["name"] or
        config.get(CONF_HOST, "")          != msg["host"] or
        config.get(CONF_PASSWORD, "")      != msg["password"] or
        config.get(CONF_INTERVAL_HIGH,   DEFAULT_INTERVAL_HIGH)   != msg["interval_high"] or
        config.get(CONF_INTERVAL_MEDIUM, DEFAULT_INTERVAL_MEDIUM) != msg["interval_medium"] or
        config.get(CONF_INTERVAL_LOW,    DEFAULT_INTERVAL_LOW)    != msg["interval_low"] or
        config.get(CONF_REAUTH_INTERVAL, DEFAULT_REAUTH_INTERVAL) != reauth_interval
    )

    update_kwargs: dict[str, Any] = {
        "title": msg["name"],
        "options": {
            **config,
            CONF_NAME:              msg["name"],
            CONF_HOST:              msg["host"],
            CONF_PASSWORD:          msg["password"],
            CONF_INTERVAL_HIGH:     msg["interval_high"],
            CONF_INTERVAL_MEDIUM:   msg["interval_medium"],
            CONF_INTERVAL_LOW:      msg["interval_low"],
            CONF_REST_DELAY:        rest_delay,
            CONF_REAUTH_INTERVAL:   reauth_interval,
            CONF_FAILURE_THRESHOLD: failure_threshold,
        },
    }
    # unique_id wpisu = adres IP — po zmianie IP aktualizujemy go,
    # o ile inny wpis nie używa już tego adresu
    if msg["host"] != entry.unique_id and not any(
        e.unique_id == msg["host"] for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry_id
    ):
        update_kwargs["unique_id"] = msg["host"]

    hass.config_entries.async_update_entry(entry, **update_kwargs)

    if needs_reload:
        await hass.config_entries.async_reload(entry_id)
    else:
        coordinator = _coordinator(hass, entry_id)
        if coordinator:
            coordinator.apply_runtime_options(rest_delay, failure_threshold)

    connection.send_result(msg["id"], {"success": True, "reloaded": needs_reload})


# ── Test connection ───────────────────────────────────────────────────────────

@websocket_api.require_admin
@websocket_api.websocket_command({
    "type": "sterbox/test_connection",
    vol.Required("entry_id"): str,
})
@websocket_api.async_response
async def ws_test_connection(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coordinator = _coordinator(hass, msg["entry_id"])
    if not coordinator:
        connection.send_error(msg["id"], "not_found", "Coordinator not found")
        return
    connection.send_result(msg["id"], await coordinator.async_test_connection())


# ── Write value — przyciski w tabeli panelu ───────────────────────────────────

@websocket_api.require_admin
@websocket_api.websocket_command({
    "type":                   "sterbox/write_value",
    vol.Required("entry_id"): str,
    vol.Required("circuit"):  vol.In(["scd", "sca"]),
    vol.Required("query"):    str,
    vol.Required("value"):    vol.Any(int, float),
})
@websocket_api.async_response
async def ws_write_value(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coordinator = _coordinator(hass, msg["entry_id"])
    if not coordinator:
        connection.send_error(msg["id"], "not_found", "Coordinator not found")
        return
    result = await coordinator.async_write_value(msg["circuit"], msg["query"], msg["value"])
    connection.send_result(msg["id"], {
        "ok": result in (WRITE_OK, WRITE_SUPERSEDED),
        "unconfirmed": result == WRITE_UNCONFIRMED,
        "expired": result == WRITE_EXPIRED,
    })


# ── Update groups — bez przeładowania (grupy to tylko porządek w panelu) ─────

@websocket_api.require_admin
@websocket_api.websocket_command({
    "type":                   "sterbox/update_groups",
    vol.Required("entry_id"): str,
    vol.Required("groups"):   list,
    vol.Optional("vars"):     list,
    vol.Optional("rev"):      str,
})
@websocket_api.async_response
async def ws_update_groups(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    entry_id   = msg["entry_id"]
    new_groups = [g for g in msg["groups"] if isinstance(g, str) and g.strip()]

    entry = hass.config_entries.async_get_entry(entry_id)
    if not entry:
        connection.send_error(msg["id"], "not_found", f"Entry {entry_id} not found")
        return

    config = _get_config(entry)
    if _reject_stale(connection, msg, config):
        return
    connection.send_result(msg["id"], await _save_lists(
        hass, entry, config, msg.get("vars", config.get(CONF_VARS, [])), new_groups))


# ── Subskrypcja na żywo — wartości i stan online bez odpytywania co 5 s ──────

def _live_payload(hass: HomeAssistant, entry_id: str) -> dict:
    entry = hass.config_entries.async_get_entry(entry_id)
    return {
        "entry_id":     entry_id,
        "rev":          _list_rev(_get_config(entry)) if entry else None,
        "online":       _get_online_status(hass, entry_id),
        "current_data": _get_current_data(hass, entry_id),
        "read_errors":  _get_read_errors(hass, entry_id),
        "cover_motion": _get_cover_motion(hass, entry_id),
        "auth_stats":   _get_auth_stats(hass, entry_id),
    }


@websocket_api.require_admin
@websocket_api.websocket_command({"type": "sterbox/subscribe"})
@callback
def ws_subscribe(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """
    Wysyła zdarzenie przy każdej zmianie danych lub stanu online dowolnej
    instancji Sterboxa. Panel aktualizuje wtedy tylko kolumnę wartości.
    """
    msg_id = msg["id"]

    @callback
    def _forward(entry_id: str) -> None:
        connection.send_message(
            websocket_api.event_message(msg_id, _live_payload(hass, entry_id))
        )

    connection.subscriptions[msg_id] = async_dispatcher_connect(
        hass, SIGNAL_LIVE_UPDATE, _forward
    )
    connection.send_result(msg_id)
    # Stan początkowy wszystkich instancji
    for entry in hass.config_entries.async_entries(DOMAIN):
        _forward(entry.entry_id)
