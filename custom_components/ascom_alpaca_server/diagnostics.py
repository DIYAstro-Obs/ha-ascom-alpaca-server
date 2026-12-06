"""Diagnostics for ASCOM Alpaca Server (Settings -> Devices & services -> ... -> Download diagnostics)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .data import AlpacaServerConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AlpacaServerConfigEntry
) -> dict[str, Any]:
    """The settings, the mapping and the devices the server offers.

    Nothing here is secret: the entry holds no password or token, the mapping only entity IDs.
    """
    runtime = entry.runtime_data
    return {
        "data": dict(entry.data),
        "options": dict(entry.options),
        "server": {"port": runtime.port, "discovery": runtime.discovery},
        "devices": [
            {
                "device_type": device.device_type,
                "device_number": device.device_number,
                "device_name": device.device_name,
                "unique_id": device.unique_id,
                "external": device.is_external,
                # how many clients are connected, not who they are
                "connected_clients": len(device.connected_clients),
            }
            for device in runtime.registry.get_all_devices()
        ],
        "computed": {
            "dew_point": runtime.derived.dew_point is not None,
            "dew_point_spread": runtime.derived.spread is not None,
        },
    }
