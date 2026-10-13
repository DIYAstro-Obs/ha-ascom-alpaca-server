"""ASCOM Alpaca Dome protocol handler (roll-off roof).

Creates an action handler for a Dome device that only has a shutter: open,
close, abort and the shutter status. Azimuth, altitude, slaving, parking and
homing are not present (the Can* flags are false, the movements report
"not implemented").

A dome can be read-only: the roof is controlled elsewhere (for example by a
Home Assistant automation) and the astronomy software only reads the shutter
status. ``CanSetShutter`` stays true, because clients such as N.I.N.A. do not
read the shutter status of a dome that cannot set the shutter; open, close and
abort are refused with an ASCOM "invalid operation" error and the cover is not
touched.

The roof can also be opened only while a safety check allows it: an optional
guard is asked before ``OpenShutter`` and answers with the reason when the
roof must not be opened. Closing and stopping are never guarded (they are the
safe direction). A read-only dome refuses the command before the guard is asked.

All platform-specific I/O is abstracted behind a DomeChannel callback.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..models import ActionHandler, DomeChannel
from ._common import (
    ERROR_INVALID_OPERATION,
    bad_request,
    common_device_info,
    driver_error,
)

# ShutterStatus enum values (ASCOM spec)
SHUTTER_OPEN = 0
SHUTTER_CLOSED = 1
SHUTTER_OPENING = 2
SHUTTER_CLOSING = 3
SHUTTER_ERROR = 4

# IDomeV2
_INTERFACE_VERSION = 2

# Boolean capabilities of a shutter-only dome
_CAPABILITIES: dict[str, bool] = {
    "cansetshutter": True,
    "canfindhome": False,
    "canpark": False,
    "cansetpark": False,
    "cansetaltitude": False,
    "cansetazimuth": False,
    "canslave": False,
    "cansyncazimuth": False,
    # state of the functions that are not present
    "athome": False,
    "atpark": False,
    "slewing": False,
}

# Properties and methods that need azimuth, altitude, home or park
_NOT_IMPLEMENTED = (
    "altitude",
    "azimuth",
    "findhome",
    "park",
    "setpark",
    "slewtoaltitude",
    "slewtoazimuth",
    "synctoazimuth",
)


# The commands that move the roof (refused when the dome is read-only)
_COMMANDS = ("openshutter", "closeshutter", "abortslew")


def _read_only(action: str) -> dict[str, Any]:
    return driver_error(
        ERROR_INVALID_OPERATION,
        f"'{action}' is refused: the roof is controlled by Home Assistant "
        "(read-only), only the shutter status can be read",
    )


def _not_implemented(action: str) -> dict[str, Any]:
    return {
        "Value": None,
        "ErrorNumber": 0x400,
        "ErrorMessage": f"'{action}' is not implemented: this dome only has a shutter",
    }


def create_dome_handler(
    channel: DomeChannel,
    device_name: str = "Dome",
    read_only: bool = False,
    open_guard: Callable[[], str | None] | None = None,
) -> ActionHandler:
    """Create an Alpaca Dome action handler.

    Args:
        channel: Abstract shutter channel (roll-off roof).
        device_name: Name reported by the Alpaca ``name`` property.
        read_only: Only the status can be read; open, close and abort are refused.
        open_guard: Asked before OpenShutter; returns None when the roof may be
            opened, otherwise the reason why not (the command is then refused).

    Returns:
        An async action handler suitable for ``AlpacaDevice.handler``.
    """

    async def handle_dome(
        action: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Handle Alpaca Dome requests."""
        action_lower = action.lower()

        # --- Common device properties (Connected is handled by the server) ---

        if action_lower == "name":
            return {"Value": device_name}

        if action_lower == "description":
            suffix = " (read-only)" if read_only else ""
            return {"Value": f"{channel.description}{suffix}"}

        if action_lower in (
            "driverinfo",
            "driverversion",
            "interfaceversion",
            "supportedactions",
        ):
            return common_device_info(action_lower, _INTERFACE_VERSION)

        # --- Shutter ---

        if action_lower == "shutterstatus":
            return {"Value": await channel.get_shutter_status()}

        if read_only and action_lower in _COMMANDS:
            return _read_only(action)

        if action_lower == "openshutter":
            reason = open_guard() if open_guard is not None else None
            if reason:
                return driver_error(
                    ERROR_INVALID_OPERATION, f"'{action}' is refused: {reason}"
                )
            await channel.open_shutter()
            return {"Value": None}

        if action_lower == "closeshutter":
            await channel.close_shutter()
            return {"Value": None}

        if action_lower == "abortslew":
            await channel.stop()
            return {"Value": None}

        # --- Capabilities and the state of what is not present ---

        if action_lower in _CAPABILITIES:
            return {"Value": _CAPABILITIES[action_lower]}

        if action_lower == "slaved":
            put_key = next(
                (k for k in (params or {}) if k.lower() == "slaved"), None
            )
            if put_key is not None and str(params[put_key]).lower() != "false":
                return _not_implemented("Slaved")
            return {"Value": False}

        if action_lower in _NOT_IMPLEMENTED:
            return _not_implemented(action)

        return bad_request(f"Action '{action}' not supported for Dome")

    return handle_dome
