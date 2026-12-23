"""Cover — roleta sterowana przez Sterbox."""
from __future__ import annotations
from datetime import datetime
import logging
from typing import Any

from homeassistant.components.cover import (
    CoverEntity,
    CoverEntityFeature,
    CoverDeviceClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CIRCUIT_SCD,
    CONF_HOST, CONF_NAME, CONF_VARS,
    DEFAULT_TRAVEL_TIME, ENTITY_COVER, PRIORITY_DEFAULT,
    VAR_COVER_DEVICE_CLASS, VAR_COVER_DOWN, VAR_COVER_FB_DN, VAR_COVER_FB_UP,
    VAR_COVER_STATE_DN, VAR_COVER_STATE_UP, VAR_COVER_TRAVEL_TIME,
    VAR_COVER_STOP, VAR_COVER_UP, VAR_COVER_VAL_DOWN,
    VAR_COVER_VAL_STOP, VAR_COVER_VAL_UP,
    VAR_ENTITY_TYPE, VAR_NAME, VAR_PRIORITY,
)
from .coordinator import SterboxCoordinator
from .entity_base import build_device_info
from .var_ids import var_unique_id

_LOGGER = logging.getLogger(__name__)



# Kolejność i pojedyncze wysyłanie zapewnia kolejka poleceń (write_queue.py)
PARALLEL_UPDATES = 0

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    config      = {**entry.data, **(entry.options or {})}
    coordinator = entry.runtime_data
    name        = config.get(CONF_NAME, entry.title)
    host        = config.get(CONF_HOST, "")
    entities = [
        SterboxCover(coordinator, var, name, host, entry.entry_id)
        for var in config.get(CONF_VARS, [])
        if var.get(VAR_ENTITY_TYPE) == ENTITY_COVER
    ]
    if entities:
        async_add_entities(entities)


class SterboxCover(CoordinatorEntity[SterboxCoordinator], CoverEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SterboxCoordinator,
        var_config: dict,
        instance_name: str,
        host: str,
        entry_id: str,
    ) -> None:
        super().__init__(coordinator)

        self._name     = var_config[VAR_NAME]
        self._up       = var_config.get(VAR_COVER_UP, "")
        self._down     = var_config.get(VAR_COVER_DOWN, "")
        self._stop_q   = var_config.get(VAR_COVER_STOP, "")
        self._state_up = var_config.get(VAR_COVER_STATE_UP, "")
        self._state_dn = var_config.get(VAR_COVER_STATE_DN, "")

        # Wartości impulsów — domyślnie 1, można ustawić 0/1/2
        self._val_up   = int(var_config.get(VAR_COVER_VAL_UP,   1))
        self._val_down = int(var_config.get(VAR_COVER_VAL_DOWN, 1))
        self._val_stop = int(var_config.get(VAR_COVER_VAL_STOP, 1))

        # Ruch bez sygnału z PLC: od polecenia w HA lub zejścia z krańcówki,
        # do krańcówki, STOP albo upływu czasu ruchu
        self._moving: str | None = None      # "opening" / "closing"
        self._last_dir: str | None = None    # "up" / "down" — ostatni znany kierunek
        self._travel_time = float(var_config.get(VAR_COVER_TRAVEL_TIME) or DEFAULT_TRAVEL_TIME)
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._limits: tuple[bool | None, bool | None] = (None, None)  # poprzednie góra, dół
        self._ignore_edges_until = 0.0
        self._priority = var_config.get(VAR_PRIORITY, PRIORITY_DEFAULT)
        self._fb_up = var_config.get(VAR_COVER_FB_UP, "")
        self._fb_dn = var_config.get(VAR_COVER_FB_DN, "")

        # device_class z konfiguracji — domyślnie blind (roleta)
        dc_map = {
            "blind":   CoverDeviceClass.BLIND,
            "shutter": CoverDeviceClass.SHUTTER,
            "curtain": CoverDeviceClass.CURTAIN,
            "awning":  CoverDeviceClass.AWNING,
            "shade":   CoverDeviceClass.SHADE,
            "garage":  CoverDeviceClass.GARAGE,
            "gate":    CoverDeviceClass.GATE,
        }
        dc_str = var_config.get(VAR_COVER_DEVICE_CLASS, "blind")
        self._attr_device_class = dc_map.get(dc_str, CoverDeviceClass.BLIND)

        self._attr_unique_id   = var_unique_id(entry_id, var_config)
        self._attr_name        = self._name
        self._attr_device_info = build_device_info(entry_id, instance_name, host)

        # Bez krańcówek stan jest zgadywany → przyciski zawsze aktywne.
        # Z krańcówkami HA zna stan i np. wyszarza „otwórz” przy otwartej rolecie.
        self._attr_assumed_state = not (self._state_up or self._state_dn)

        features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE
        if self._stop_q:
            features |= CoverEntityFeature.STOP
        self._attr_supported_features = features

    # ── Stan z krańcówek ──────────────────────────────────────────────────────

    def _read_state(self, key_suffix: str) -> bool | None:
        if not self.coordinator.data:
            return None
        val = self.coordinator.data.get(f"{self._name}_{key_suffix}")
        return None if val is None else bool(int(val))

    @property
    def is_closed(self) -> bool | None:
        val = self._read_state("state_dn")
        if val is None and self._read_state("state_up"):
            return False  # bez krańcówki dolnej, ale na pewno na górze
        return val

    @property
    def is_open(self) -> bool | None:
        return self._read_state("state_up")

    @property
    def is_opening(self) -> bool:
        # Jeśli krańcówka góra aktywna — nie otwiera się
        if self._read_state("state_up"):
            return False
        # Feedback z PLC — przekaźnik góra aktywny (priorytet nad stanem lokalnym)
        if self._fb_up and self.coordinator.data:
            val = self.coordinator.data.get(f"{self._name}_fb_up")
            if val is not None:
                return bool(int(val))
        # Fallback lokalny
        return self._moving == "opening"

    @property
    def is_closing(self) -> bool:
        # Jeśli krańcówka dół aktywna — nie zamyka się
        if self._read_state("state_dn"):
            return False
        # Feedback z PLC — przekaźnik dół aktywny (priorytet nad stanem lokalnym)
        if self._fb_dn and self.coordinator.data:
            val = self.coordinator.data.get(f"{self._name}_fb_dn")
            if val is not None:
                return bool(int(val))
        # Fallback lokalny
        return self._moving == "closing"

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    # ── Ruch ──────────────────────────────────────────────────────────────────

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._stop_timer)
        self._limits = (self._read_state("state_up"), self._read_state("state_dn"))
        self._publish_motion()

    @callback
    def _stop_timer(self) -> None:
        if self._cancel_timer:
            self._cancel_timer()
            self._cancel_timer = None

    @callback
    def _set_moving(self, moving: str | None) -> None:
        self._stop_timer()
        self._moving = moving
        if moving:
            self._cancel_timer = async_call_later(
                self.hass, self._travel_time, self._travel_time_over)

    @callback
    def _travel_time_over(self, _now: datetime) -> None:
        """Krańcówka się nie odezwała: roleta stoi gdzieś po drodze. Nic nie jest wysyłane."""
        self._cancel_timer = None
        self._moving = None
        self._write_state()

    @callback
    def _publish_motion(self) -> None:
        moving = "up" if self.is_opening else "down" if self.is_closing else None
        self._last_dir = moving or self._last_dir
        self.coordinator.set_cover_motion(self._name, moving, self._last_dir)

    @callback
    def _write_state(self) -> None:
        self._publish_motion()
        self.async_write_ha_state()

    @callback
    def _track_limits(self) -> None:
        """Dojazd do krańcówki kończy ruch, zejście z niej zdradza kierunek (np. przycisk na ścianie)."""
        was_up, was_dn = self._limits
        up, dn = self._read_state("state_up"), self._read_state("state_dn")
        self._limits = (up, dn)
        arrived = (up and was_up is False) or (dn and was_dn is False)
        if arrived or (up and self._moving == "opening") or (dn and self._moving == "closing"):
            self._set_moving(None)
            return
        # Po poleceniu kierunek jest znany, a tuż po STOP odczyt pokazuje jeszcze
        # ruch sprzed zatrzymania
        if self._moving or self.hass.loop.time() < self._ignore_edges_until:
            return
        if was_dn and dn is False:
            self._set_moving("opening")
        elif was_up and up is False:
            self._set_moving("closing")

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.coordinator.last_update_success:
            self._track_limits()
        else:
            # Po zaniku sterownika nie wiadomo, czy i dokąd roleta jedzie
            self._set_moving(None)
            self._last_dir = None
            self._limits   = (None, None)
        self._publish_motion()
        super()._handle_coordinator_update()

    # ── Sterowanie ────────────────────────────────────────────────────────────

    async def async_open_cover(self, **kwargs: Any) -> None:
        if not self._up:
            return
        if not await self.coordinator.async_write_or_raise(CIRCUIT_SCD, self._up, self._val_up):
            return  # zastąpione przez STOP lub nowszy ruch
        self._set_moving("opening")
        self._write_state()

    async def async_close_cover(self, **kwargs: Any) -> None:
        if not self._down:
            return
        if not await self.coordinator.async_write_or_raise(CIRCUIT_SCD, self._down, self._val_down):
            return  # zastąpione przez STOP lub nowszy ruch
        self._set_moving("closing")
        self._write_state()

    async def async_stop_cover(self, **kwargs: Any) -> None:
        if not self._stop_q:
            return
        await self.coordinator.async_write_or_raise(CIRCUIT_SCD, self._stop_q, self._val_stop)
        self._ignore_edges_until = (
            self.hass.loop.time() + self.coordinator.poll_interval(self._priority) + 2)
        self._set_moving(None)
        self._write_state()
