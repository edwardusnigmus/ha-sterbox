"""Diagnostyka — Ustawienia → Urządzenia i usługi → Sterbox → ⋮ → Pobierz diagnostykę."""
from __future__ import annotations
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_PASSWORD
from .coordinator import SterboxConfigEntry
from .util import get_manifest_version

TO_REDACT = {CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SterboxConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    buckets = coordinator._buckets
    return {
        "integration_version": get_manifest_version(),
        "entry": {
            "title":   entry.title,
            "data":    async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "coordinator": {
            "host":                 coordinator.host,
            "password_set":         bool(coordinator.password),
            "last_update_success":  coordinator.last_update_success,
            "consecutive_failures": coordinator._consecutive_failures,
            "offline":              coordinator._offline,
            "offline_after_s":      coordinator.offline_after,
            "failure_threshold":    coordinator._failure_threshold,
            "rest_delay":           coordinator._rest_delay,
            "reauth_interval_min":  coordinator._reauth_interval,
            "intervals_s":          dict(coordinator._intervals),
            "auth_stats":           coordinator.auth_stats,
            "queries_per_priority": {p: len(b) for p, b in buckets.items()},
            "buckets": {
                p: [
                    {"circuit": v["circuit"], "query": v["query"], "entities": v.get("names", [])}
                    for v in b
                ]
                for p, b in buckets.items()
            },
            "error_counters":       dict(coordinator._error_counters),
            "read_errors":          dict(coordinator.read_errors),
            "current_data":         dict(coordinator.data or {}),
        },
    }
