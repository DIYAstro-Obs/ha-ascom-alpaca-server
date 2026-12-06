"""Sensor platform of ASCOM Alpaca Server: the dew point and the dew point spread, computed from the
ObservingConditions mapping.

The entities exist only while the value can be computed (see ``DerivedChannels`` in ``ha_bridge``).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .alpaca.const import SERVER_VERSION
from .const import DOMAIN, INTEGRATION_NAME
from .data import AlpacaServerConfigEntry, ServerRuntimeData

_LOGGER = logging.getLogger(__name__)

# The sensors only read states of Home Assistant: no limit on parallel updates
PARALLEL_UPDATES = 0

# The values are read from the mapped sensors: no subscription that would have to follow a new mapping
SCAN_INTERVAL = timedelta(seconds=60)

UNIQUE_ID_DEW_POINT = "dew_point"
UNIQUE_ID_DEW_POINT_SPREAD = "dew_point_spread"

DEW_POINT_METHOD = "Computed from temperature and humidity (Magnus formula)"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpacaServerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors for the values that can be computed."""
    runtime = entry.runtime_data
    derived = runtime.derived

    entities: list[_DerivedSensor] = []
    if derived.dew_point is not None:
        entities.append(ComputedDewPointSensor(entry, runtime))
    if derived.spread is not None:
        entities.append(DewPointSpreadSensor(entry, runtime))

    _remove_stale_entities(hass, entry, {entity.unique_id for entity in entities})
    async_add_entities(entities, True)


def _remove_stale_entities(
    hass: HomeAssistant, entry: AlpacaServerConfigEntry, wanted: set[str]
) -> None:
    """Remove the registry entries of values that cannot be computed any more (the mapping changed)."""
    registry = er.async_get(hass)
    ours = {f"{entry.entry_id}_{UNIQUE_ID_DEW_POINT}", f"{entry.entry_id}_{UNIQUE_ID_DEW_POINT_SPREAD}"}
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.unique_id in ours and registered.unique_id not in wanted:
            registry.async_remove(registered.entity_id)


class _DerivedSensor(SensorEntity):
    """A value that the server computes from the ObservingConditions mapping, in degrees Celsius."""

    _attr_has_entity_name = True
    _attr_should_poll = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1

    _field = ""  # attribute of DerivedChannels
    _unique_suffix = ""

    def __init__(self, entry: AlpacaServerConfigEntry, runtime: ServerRuntimeData) -> None:
        self._entry = entry
        self._runtime = runtime
        self._attr_unique_id = f"{entry.entry_id}_{self._unique_suffix}"
        self._attr_native_value: float | None = None
        # A service inside Home Assistant, not a device of its own
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=INTEGRATION_NAME,
            manufacturer="ASCOM Alpaca Server",
            model="Alpaca server",
            sw_version=SERVER_VERSION,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """The value is there (the sources report)."""
        return self._attr_native_value is not None

    async def async_update(self) -> None:
        """Read the value: the channel follows the current mapping."""
        channel = getattr(self._runtime.derived, self._field)
        value = None if channel is None else await channel.get_value()
        self._attr_native_value = None if value is None else round(value, 1)


class ComputedDewPointSensor(_DerivedSensor):
    """The dew point, computed from temperature and humidity (only exists when no dew point is mapped)."""

    _attr_name = "Dew Point"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_extra_state_attributes = {"method": DEW_POINT_METHOD}
    _field = "dew_point"
    _unique_suffix = UNIQUE_ID_DEW_POINT


class DewPointSpreadSensor(_DerivedSensor):
    """Temperature minus dew point.

    A difference of temperatures: no device class "temperature", Home Assistant would convert it like
    an absolute temperature when the user prefers Fahrenheit.
    """

    _attr_name = "Dew Point Spread"
    _attr_icon = "mdi:water-thermometer"
    _field = "spread"
    _unique_suffix = UNIQUE_ID_DEW_POINT_SPREAD
