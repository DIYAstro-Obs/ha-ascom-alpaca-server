"""Runtime data of a config entry (``entry.runtime_data``)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry

from .alpaca import AlpacaDeviceRegistry, AlpacaServer
from .ha_bridge import DerivedChannels


@dataclass
class ServerRuntimeData:
    """What one loaded entry keeps.

    The registration API for other integrations stays in ``hass.data[ALPACA_SERVER_API_KEY]``: it is an
    interface and has to survive a reload (see CLAUDE.md).
    """

    registry: AlpacaDeviceRegistry
    server: AlpacaServer
    # Port and discovery the running server was started with: a change needs a reload
    port: int
    discovery: bool
    # The computed values of the current mapping (read by the sensors); replaced when the mapping changes
    derived: DerivedChannels
    # Which sensors were created at setup: a change needs a reload
    derived_flags: tuple[bool, bool]


type AlpacaServerConfigEntry = ConfigEntry[ServerRuntimeData]
