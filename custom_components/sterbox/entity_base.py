"""Bazowa klasa encji Sterboxa — DeviceInfo i unique_id oparte o stałe identyfikatory."""
from __future__ import annotations
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN, VAR_ICON
from .coordinator import SterboxCoordinator
from .util import get_manifest_version
from .var_ids import var_unique_id


def build_device_info(entry_id: str, instance_name: str, host: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name=instance_name,
        manufacturer="ENIGMA",
        model="Sterbox HA API Integration",
        sw_version=get_manifest_version(),
        configuration_url=f"http://{host}",
    )


class SterboxEntity(CoordinatorEntity[SterboxCoordinator]):
    """
    Bazowa klasa encji.
    _attr_has_entity_name = True — HA buduje friendly_name jako:
        "{device.name} {entity.name}"
    np. "Dom temp_k", "Garaż ro1_stan"
    """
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
        self._var_name = var_config["name"]
        # unique_id oparty o stały numer zmiennej
        self._attr_unique_id  = var_unique_id(entry_id, var_config)
        # Nazwa encji — tylko fragment po nazwie urządzenia
        self._attr_name       = self._var_name
        self._attr_device_info = build_device_info(entry_id, instance_name, host)

        # Ikona MDI — opcjonalna, wspólna dla wszystkich typów encji zapisu
        icon = var_config.get(VAR_ICON, "")
        if icon:
            self._attr_icon = icon
