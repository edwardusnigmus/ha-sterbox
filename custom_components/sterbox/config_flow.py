"""Config Flow — dane urządzenia. Zmiennymi zarządza panel boczny Sterbox.

- Dodanie:              nazwa, IP, hasło, interwały (z testem połączenia)
- Zmień konfigurację:   IP i hasło (z testem połączenia) — reconfigure flow
- Opcje (⚙️):           nazwa, interwały, przerwa między paczkami
"""
from __future__ import annotations
import logging
from typing import Any
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import callback
from .const import (
    CONF_HOST, CONF_INTERVAL_HIGH, CONF_INTERVAL_LOW, CONF_INTERVAL_MEDIUM,
    CONF_NAME, CONF_PASSWORD, CONF_REST_DELAY, CONF_VARS,
    DEFAULT_INTERVAL_HIGH, DEFAULT_INTERVAL_LOW, DEFAULT_INTERVAL_MEDIUM,
    DEFAULT_REST_DELAY, DOMAIN,
)
from .util import async_check_connection

_LOGGER = logging.getLogger(__name__)

# OptionsFlowWithReload przeładowuje wpis po zapisie opcji (zastępuje update listener).
try:
    from homeassistant.config_entries import OptionsFlowWithReload as _BaseOptionsFlow
except ImportError:  # pragma: no cover
    _BaseOptionsFlow = config_entries.OptionsFlow


def _intervals_schema(defaults: dict) -> dict:
    return {
        vol.Optional(CONF_INTERVAL_HIGH,
            default=defaults.get(CONF_INTERVAL_HIGH, DEFAULT_INTERVAL_HIGH)
        ): vol.All(int, vol.Range(min=1, max=60)),
        vol.Optional(CONF_INTERVAL_MEDIUM,
            default=defaults.get(CONF_INTERVAL_MEDIUM, DEFAULT_INTERVAL_MEDIUM)
        ): vol.All(int, vol.Range(min=1, max=300)),
        vol.Optional(CONF_INTERVAL_LOW,
            default=defaults.get(CONF_INTERVAL_LOW, DEFAULT_INTERVAL_LOW)
        ): vol.All(int, vol.Range(min=1, max=3600)),
        vol.Optional(CONF_REST_DELAY,
            default=defaults.get(CONF_REST_DELAY, DEFAULT_REST_DELAY)
        ): vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
    }


def _connection_schema(defaults: dict) -> dict:
    return {
        vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
        vol.Optional(CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")): str,
    }


def _device_schema(defaults: dict | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema({
        vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, "Sterbox")): str,
        **_connection_schema(defaults),
        **_intervals_schema(defaults),
    })


class SterboxConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Dane urządzenia. Zmienne dodaje się przez panel boczny."""

    VERSION = 2  # 2: stałe numery zmiennych (1.2.0)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            # Jeden wpis na adres IP
            await self.async_set_unique_id(host)
            self._abort_if_unique_id_configured()

            error = await async_check_connection(
                self.hass, host, user_input.get(CONF_PASSWORD, "")
            )
            if error:
                errors["base"] = error
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={
                        CONF_NAME:            user_input[CONF_NAME],
                        CONF_HOST:            host,
                        CONF_PASSWORD:        user_input.get(CONF_PASSWORD, ""),
                        CONF_INTERVAL_HIGH:   user_input.get(CONF_INTERVAL_HIGH, DEFAULT_INTERVAL_HIGH),
                        CONF_INTERVAL_MEDIUM: user_input.get(CONF_INTERVAL_MEDIUM, DEFAULT_INTERVAL_MEDIUM),
                        CONF_INTERVAL_LOW:    user_input.get(CONF_INTERVAL_LOW, DEFAULT_INTERVAL_LOW),
                        CONF_REST_DELAY:      user_input.get(CONF_REST_DELAY, DEFAULT_REST_DELAY),
                        CONF_VARS: [],  # zmienne dodaje panel
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=_device_schema(user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zmiana adresu IP lub hasła (Ustawienia → Sterbox → ⋮ → Zmień konfigurację)."""
        entry  = self._get_reconfigure_entry()
        config = {**entry.data, **(entry.options or {})}
        errors: dict[str, str] = {}

        if user_input is not None:
            host     = user_input[CONF_HOST].strip()
            password = user_input.get(CONF_PASSWORD, "")
            if host != entry.unique_id:
                await self.async_set_unique_id(host)
                self._abort_if_unique_id_configured()

            error = await async_check_connection(self.hass, host, password)
            if error:
                errors["base"] = error
            else:
                # Sprawdzanie trwa, więc bierzemy ustawienia z chwili zapisu
                config = {**entry.data, **(entry.options or {})}
                # Opcje mają pierwszeństwo nad danymi — aktualizujemy oba miejsca,
                # zmienne, grupy i pozostałe ustawienia zostają bez zmian.
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=host,
                    data={**entry.data, CONF_HOST: host, CONF_PASSWORD: password},
                    options={**config, CONF_HOST: host, CONF_PASSWORD: password},
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(_connection_schema(user_input or config)),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: config_entries.ConfigEntry) -> SterboxOptionsFlow:
        return SterboxOptionsFlow(entry)


class SterboxOptionsFlow(_BaseOptionsFlow):
    """Opcje (⚙️): nazwa i interwały. IP/hasło zmienia się w „Zmień konfigurację”,
    zmienne w panelu. Pozostałe ustawienia są zachowywane bez zmian."""

    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self._config = {**entry.data, **(entry.options or {})}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            # Stan z chwili zapisu, nie z otwarcia okna: w międzyczasie panel
            # mógł dodać zmienne
            entry = self.config_entry
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={**entry.data, **(entry.options or {}), **user_input},
            )
        cfg = self._config
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_NAME, default=cfg.get(CONF_NAME, "Sterbox")): str,
                **_intervals_schema(cfg),
            }),
        )
