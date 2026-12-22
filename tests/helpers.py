"""Wspólne dane i konfiguracja wpisu integracji."""
from pytest_homeassistant_custom_component.common import MockConfigEntry

COVER = {
    "name": "Roleta", "entity_type": "cover", "up": "r_up", "down": "r_dn", "stop": "r_s",
    "state_up": "r_ku", "state_dn": "r_kd", "val_up": 2, "val_down": 2, "val_stop": 2,
    "priority": "medium", "group": "",
}
TEMP = {
    "name": "Temp", "circuit": "gca", "query": "t1", "entity_type": "sensor",
    "priority": "low", "group": "",
}
BASE = {"r_ku": 0, "r_kd": 1, "t1": "21,5"}
ROLETA, CZUJNIK = "cover.s_roleta", "sensor.s_temp"


async def setup(hass, sim, variables, **options):
    entry = MockConfigEntry(domain="sterbox", title="S", data={}, options={
        "name": "S", "host": sim.host, "password": sim.password, "interval_high": 1,
        "interval_medium": 1, "interval_low": 2, "rest_delay": 0, "vars": variables, **options})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
