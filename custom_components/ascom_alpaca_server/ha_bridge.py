"""Bridge between Home Assistant entities and the Alpaca protocol layer.

This module is the **only** place where HA-specific I/O (state reads, service
calls) is wired into the abstract Alpaca handler callbacks.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .alpaca import (
    AlpacaDevice,
    AlpacaDeviceRegistry,
    CalibratorChannel,
    DomeChannel,
    OCSensorChannel,
    SwitchChannel,
    DEVICE_TYPE_COVERCALIBRATOR,
    DEVICE_TYPE_DOME,
    DEVICE_TYPE_OBSERVINGCONDITIONS,
    DEVICE_TYPE_SWITCH,
)
from .alpaca.handlers import (
    create_covercalibrator_handler,
    create_dome_handler,
    create_oc_handler,
    create_switch_handler,
)
from .alpaca.handlers._common import DeviceError
from .alpaca.handlers.dome import (
    SHUTTER_CLOSED,
    SHUTTER_CLOSING,
    SHUTTER_ERROR,
    SHUTTER_OPEN,
    SHUTTER_OPENING,
)
from .const import (
    CONF_CALIBRATOR_BRIGHTNESS_ENTITY,
    CONF_CALIBRATOR_ONOFF_ENTITY,
    CONF_DOME_COVER_ENTITY,
    CONF_DOME_READ_ONLY,
    CONF_DOME_SAFETY_ENTITY,
    CONF_OBSERVING_CONDITIONS,
    CONF_SWITCH_ENTITIES,
    CONF_SWITCH_NAMES,
)
from .derived import dew_point, dew_point_spread
from .unit_conversion import to_alpaca_unit, weather_value

_LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@dataclass
class DerivedChannels:
    """The values computed from the ObservingConditions mapping (None: not possible with this mapping).

    The sensors of the integration read them; ``flags`` tells which sensors exist.
    """

    dew_point: OCSensorChannel | None = None  # computed from temperature and humidity (none is mapped)
    spread: OCSensorChannel | None = None  # temperature minus dew point (mapped or computed)

    @property
    def flags(self) -> tuple[bool, bool]:
        """Which sensors exist: a change of the flags needs a reload of the integration."""
        return (self.dew_point is not None, self.spread is not None)


def rebuild_devices(
    registry: AlpacaDeviceRegistry,
    hass: HomeAssistant,
    options: dict[str, Any],
) -> DerivedChannels:
    """Rebuild all internal devices from HA config options.

    Called on startup and whenever options change. External devices are
    preserved automatically by the registry. Returns the computed values of the
    ObservingConditions device.
    """
    derived = DerivedChannels()
    # The clients that are connected to a device stay connected when the devices are built again
    connected = {
        device.unique_id: device.connected_clients
        for device in registry.get_all_devices()
        if not device.is_external
    }
    registry.remove_internal_devices()

    # --- Switch container ---
    switch_entity_ids: list[str] = options.get(CONF_SWITCH_ENTITIES, [])
    switch_names: dict[str, str] = options.get(CONF_SWITCH_NAMES, {})
    if switch_entity_ids:
        channels = _build_switch_channels(hass, switch_entity_ids, switch_names)
        handler = create_switch_handler(channels, device_name="HA Switches")
        device_number = registry.allocate_number(DEVICE_TYPE_SWITCH)
        registry.add_device(
            AlpacaDevice(
                device_type=DEVICE_TYPE_SWITCH,
                device_number=device_number,
                device_name="HA Switches",
                unique_id=registry.unique_id_for(f"internal:{DEVICE_TYPE_SWITCH}"),
                handler=handler,
                is_external=False,
            )
        )

    # --- ObservingConditions ---
    oc_mapping: dict[str, str] = options.get(CONF_OBSERVING_CONDITIONS, {})
    if any(oc_mapping.values()):
        channels_oc = _build_oc_channels(hass, oc_mapping)
        extras = build_oc_extras(channels_oc)
        dew = channels_oc.get("dewpoint")
        derived = DerivedChannels(
            dew_point=dew if dew is not None and dew.computed else None,
            spread=extras.get("DewPointSpread"),
        )
        handler_oc = create_oc_handler(
            channels_oc, device_name="HA ObservingConditions", actions=extras
        )
        device_number_oc = registry.allocate_number(
            DEVICE_TYPE_OBSERVINGCONDITIONS
        )
        registry.add_device(
            AlpacaDevice(
                device_type=DEVICE_TYPE_OBSERVINGCONDITIONS,
                device_number=device_number_oc,
                device_name="HA ObservingConditions",
                unique_id=registry.unique_id_for(
                    f"internal:{DEVICE_TYPE_OBSERVINGCONDITIONS}"
                ),
                handler=handler_oc,
                is_external=False,
            )
        )

    # --- CoverCalibrator ---
    cal_onoff: str = options.get(CONF_CALIBRATOR_ONOFF_ENTITY, "")
    cal_brightness: str = options.get(CONF_CALIBRATOR_BRIGHTNESS_ENTITY, "")
    if cal_onoff or cal_brightness:
        channel_cal = _build_calibrator_channel(
            hass, cal_onoff, cal_brightness
        )
        handler_cal = create_covercalibrator_handler(
            channel_cal, device_name="HA CoverCalibrator"
        )
        device_number_cal = registry.allocate_number(
            DEVICE_TYPE_COVERCALIBRATOR
        )
        registry.add_device(
            AlpacaDevice(
                device_type=DEVICE_TYPE_COVERCALIBRATOR,
                device_number=device_number_cal,
                device_name="HA CoverCalibrator",
                unique_id=registry.unique_id_for(
                    f"internal:{DEVICE_TYPE_COVERCALIBRATOR}"
                ),
                handler=handler_cal,
                is_external=False,
            )
        )

    # --- Dome (roll-off roof from a cover entity) ---
    dome_cover: str = options.get(CONF_DOME_COVER_ENTITY, "")
    if dome_cover:
        dome_safety: str = options.get(CONF_DOME_SAFETY_ENTITY, "")
        channel_dome = _build_dome_channel(hass, dome_cover, dome_safety)
        handler_dome = create_dome_handler(
            channel_dome,
            device_name="HA Dome",
            read_only=bool(options.get(CONF_DOME_READ_ONLY, False)),
            open_guard=_build_open_guard(hass, dome_safety) if dome_safety else None,
        )
        device_number_dome = registry.allocate_number(DEVICE_TYPE_DOME)
        registry.add_device(
            AlpacaDevice(
                device_type=DEVICE_TYPE_DOME,
                device_number=device_number_dome,
                device_name="HA Dome",
                unique_id=registry.unique_id_for(f"internal:{DEVICE_TYPE_DOME}"),
                handler=handler_dome,
                is_external=False,
            )
        )

    for device in registry.get_all_devices():
        if not device.is_external and device.unique_id in connected:
            device.connected_clients = connected[device.unique_id]

    internal = len([d for d in registry.get_all_devices() if not d.is_external])
    external = len([d for d in registry.get_all_devices() if d.is_external])
    _LOGGER.info(
        "Internal devices rebuilt: %d total (%d internal, %d external)",
        internal + external,
        internal,
        external,
    )
    return derived


# How long a command waits for its Home Assistant service
_SERVICE_TIMEOUT = 10


async def _call_service(
    hass: HomeAssistant, domain: str, service: str, data: dict[str, Any]
) -> None:
    """Call a service and wait for it: a failure reaches the Alpaca client instead of the log only."""
    try:
        async with asyncio.timeout(_SERVICE_TIMEOUT):
            await hass.services.async_call(domain, service, data, blocking=True)
    except HomeAssistantError as err:
        raise DeviceError(f"{domain}.{service} failed: {err}") from err
    except TimeoutError as err:
        raise DeviceError(
            f"{domain}.{service} did not finish within {_SERVICE_TIMEOUT} s"
        ) from err


def _has_no_value(state: Any) -> bool:
    """The entity does not exist or reports no value (unavailable, unknown)."""
    return state is None or state.state in ("unavailable", "unknown")


# ---------------------------------------------------------------------------
# Switch channel factory
# ---------------------------------------------------------------------------


def _build_switch_channels(
    hass: HomeAssistant,
    entity_ids: list[str],
    switch_names: dict[str, str] | None = None,
) -> list[SwitchChannel]:
    """Create SwitchChannel instances for the given HA switch entity IDs."""
    channels: list[SwitchChannel] = []
    
    if switch_names is None:
        switch_names = {}

    for entity_id in entity_ids:

        async def _get_state(eid: str = entity_id) -> bool | None:
            state = hass.states.get(eid)
            if _has_no_value(state):
                return None
            return state.state == "on"

        async def _set_state(
            target: bool, eid: str = entity_id
        ) -> None:
            service = "turn_on" if target else "turn_off"
            # every domain of SWITCH_DOMAINS has turn_on and turn_off
            await _call_service(
                hass, eid.split(".", 1)[0], service, {"entity_id": eid}
            )

        # Determine the name to expose via Alpaca
        custom_name = switch_names.get(entity_id)
        if custom_name:
            export_name = custom_name
        else:
            # Fallback to HA friendly name, or just the entity_id
            state = hass.states.get(entity_id)
            if state and state.name:
                export_name = state.name
            else:
                export_name = entity_id

        channels.append(
            SwitchChannel(
                name=export_name,
                description=f"HA entity: {entity_id}",
                get_state=_get_state,
                set_state=_set_state,
            )
        )

    return channels


# ---------------------------------------------------------------------------
# ObservingConditions channel factory
# ---------------------------------------------------------------------------


def _build_oc_channels(
    hass: HomeAssistant,
    oc_mapping: dict[str, list[str]],
) -> dict[str, OCSensorChannel]:
    """Create OCSensorChannel instances with multi-entity fallback."""
    channels: dict[str, OCSensorChannel] = {}

    for prop_name, entity_ids in oc_mapping.items():
        if not entity_ids:
            continue

        async def _get_value(
            prop: str = prop_name, eids: list[str] = entity_ids
        ) -> float | None:
            for eid in eids:
                state = hass.states.get(eid)
                if state is None or state.state in (
                    "unavailable", "unknown",
                ):
                    continue
                if eid.startswith("weather."):
                    # the state is the weather condition, the values are attributes
                    weather = weather_value(prop, state.attributes)
                    if weather is not None:
                        return weather
                    continue
                try:
                    value = float(state.state)
                except (ValueError, TypeError):
                    continue
                return to_alpaca_unit(
                    prop, value, state.attributes.get("unit_of_measurement")
                )
            return None

        async def _get_seconds(eids: list[str] = entity_ids) -> float | None:
            for eid in eids:
                state = hass.states.get(eid)
                if _has_no_value(state):
                    continue
                # last_reported moves with every report of the sensor, last_updated only when the
                # value changes: a sensor that keeps reporting the same value is not old
                reported = getattr(state, "last_reported", None) or state.last_updated
                if reported:
                    return (dt_util.utcnow() - reported).total_seconds()
            return None

        desc_parts = ", ".join(entity_ids)
        channels[prop_name] = OCSensorChannel(
            property_name=prop_name,
            description=f"HA entities: {desc_parts}",
            get_value=_get_value,
            get_seconds_since_update=_get_seconds,
        )

    # No dew point mapped, but temperature and humidity are: compute it (a mapped dew point always wins)
    temperature, humidity = channels.get("temperature"), channels.get("humidity")
    if "dewpoint" not in channels and temperature is not None and humidity is not None:
        channels["dewpoint"] = _computed_channel(
            "dewpoint",
            "Computed from temperature and humidity (Magnus formula)",
            temperature,
            humidity,
            dew_point,
        )

    return channels


def _computed_channel(
    prop: str,
    description: str,
    first: OCSensorChannel,
    second: OCSensorChannel,
    compute: Any,
) -> OCSensorChannel:
    """A channel whose value is computed from two other channels (None while one of them has no value)."""

    async def _get_value() -> float | None:
        return compute(await first.get_value(), await second.get_value())

    async def _get_seconds() -> float | None:
        ages = [await first.get_seconds_since_update(), await second.get_seconds_since_update()]
        return None if None in ages else max(ages)

    return OCSensorChannel(
        property_name=prop,
        description=description,
        get_value=_get_value,
        get_seconds_since_update=_get_seconds,
        computed=True,
    )


def build_oc_extras(channels: dict[str, OCSensorChannel]) -> dict[str, OCSensorChannel]:
    """The custom actions of the ObservingConditions device: ``DewPointSpread`` (temperature minus dew point)
    when both are there, mapped or computed."""
    temperature, dew = channels.get("temperature"), channels.get("dewpoint")
    if temperature is None or dew is None:
        return {}
    return {
        "DewPointSpread": _computed_channel(
            "dewpointspread",
            "Temperature minus dew point",
            temperature,
            dew,
            dew_point_spread,
        )
    }


# ---------------------------------------------------------------------------
# CoverCalibrator channel factory
# ---------------------------------------------------------------------------


_CALIBRATOR_MAX_BRIGHTNESS = 255


def _build_calibrator_channel(
    hass: HomeAssistant,
    onoff_entity: str,
    brightness_entity: str,
) -> CalibratorChannel:
    """Create a CalibratorChannel from one or two HA entities.

    Supported combinations:
    - light only           → on/off + brightness from the light
    - switch only          → on/off only, brightness is binary (0 or max)
    - switch + number      → on/off from switch, brightness from number
    - number only          → on = value > 0, brightness from number
    - light + number       → on/off from light, brightness from number
    - switch + light       → on/off from switch, brightness from the light

    The brightness scale is 0-255 for lights and switches; for a number
    entity it is 0 up to the entity's ``max`` attribute.
    """
    # Determine the on/off entity domain
    onoff_domain = ""
    if onoff_entity:
        onoff_domain = onoff_entity.split(".", 1)[0]  # "light", "switch", etc.

    brightness_domain = ""
    if brightness_entity:
        brightness_domain = brightness_entity.split(".", 1)[0]

    # Determine if we have brightness control
    has_brightness = (
        brightness_entity  # explicit brightness entity (number/light)
        or onoff_domain == "light"  # light entities have brightness attribute
    )

    # A light that only provides brightness (distinct from the on/off entity)
    separate_light = bool(
        brightness_entity
        and brightness_domain == "light"
        and brightness_entity != onoff_entity
    )

    # --- get_max_brightness ---
    def _get_max_brightness() -> int:
        if brightness_entity and brightness_domain in ("number", "input_number"):
            state = hass.states.get(brightness_entity)
            if state is not None:
                try:
                    return max(1, int(float(state.attributes.get("max"))))
                except (ValueError, TypeError):
                    pass
        return _CALIBRATOR_MAX_BRIGHTNESS

    # --- get_is_on ---
    if onoff_entity:
        async def _get_is_on() -> bool | None:
            state = hass.states.get(onoff_entity)
            if _has_no_value(state):
                return None
            return state.state == "on"
    else:
        # no on/off entity: a light is on when it says so, a number when its value is above 0
        async def _get_is_on() -> bool | None:
            state = hass.states.get(brightness_entity)
            if _has_no_value(state):
                return None
            if brightness_domain == "light":
                return state.state == "on"
            try:
                return float(state.state) > 0
            except (ValueError, TypeError):
                return None

    # --- get_brightness ---
    if brightness_entity and brightness_domain in ("number", "input_number"):
        # Brightness from a number entity (value assumed 0–max)
        async def _get_brightness() -> int | None:
            state = hass.states.get(brightness_entity)
            if _has_no_value(state):
                return None
            try:
                return int(float(state.state))
            except (ValueError, TypeError):
                return 0
    elif onoff_domain == "light" or brightness_domain == "light":
        # Brightness from a light entity's brightness attribute
        light_eid = brightness_entity or onoff_entity

        async def _get_brightness() -> int | None:
            state = hass.states.get(light_eid)
            if _has_no_value(state):
                return None
            if state.state != "on":
                return 0
            raw = state.attributes.get("brightness", 0)
            try:
                return int(raw) if raw is not None else 0
            except (ValueError, TypeError):
                return 0
    else:
        # switch-only: binary brightness
        async def _get_brightness() -> int | None:
            state = hass.states.get(onoff_entity)
            if _has_no_value(state):
                return None
            return _CALIBRATOR_MAX_BRIGHTNESS if state.state == "on" else 0

    # --- turn_on ---
    async def _turn_on(brightness: int) -> None:
        # Set brightness first if separate entity
        if brightness_entity and brightness_domain in ("number", "input_number"):
            await _call_service(
                hass,
                brightness_domain,
                "set_value",
                {"entity_id": brightness_entity, "value": brightness},
            )

        # A separate brightness light always receives the brightness
        if separate_light:
            await _call_service(
                hass,
                "light",
                "turn_on",
                {"entity_id": brightness_entity, "brightness": brightness},
            )

        # Turn on the on/off entity
        if onoff_entity and onoff_domain == "light":
            service_data: dict[str, Any] = {"entity_id": onoff_entity}
            # Only pass brightness if this light itself controls it
            if not brightness_entity or brightness_entity == onoff_entity:
                service_data["brightness"] = brightness
            await _call_service(hass, "light", "turn_on", service_data)
        elif onoff_entity and onoff_domain == "switch":
            await _call_service(
                hass, "switch", "turn_on", {"entity_id": onoff_entity}
            )
        elif not onoff_entity and brightness_domain in (
            "number", "input_number"
        ):
            # number-only: setting value > 0 is "turning on"
            pass  # already set above

    # --- turn_off ---
    async def _turn_off() -> None:
        if brightness_entity and brightness_domain in ("number", "input_number"):
            await _call_service(
                hass,
                brightness_domain,
                "set_value",
                {"entity_id": brightness_entity, "value": 0},
            )
        if separate_light:
            await _call_service(
                hass, "light", "turn_off", {"entity_id": brightness_entity}
            )
        if onoff_entity and onoff_domain == "light":
            await _call_service(
                hass, "light", "turn_off", {"entity_id": onoff_entity}
            )
        elif onoff_entity and onoff_domain == "switch":
            await _call_service(
                hass, "switch", "turn_off", {"entity_id": onoff_entity}
            )

    # Build description
    parts = []
    if onoff_entity:
        parts.append(f"on/off: {onoff_entity}")
    if brightness_entity:
        parts.append(f"brightness: {brightness_entity}")
    description = f"HA CoverCalibrator ({', '.join(parts)})"
    name = onoff_entity or brightness_entity

    return CalibratorChannel(
        name=name,
        description=description,
        get_max_brightness=_get_max_brightness,
        get_brightness=_get_brightness,
        get_is_on=_get_is_on,
        turn_on=_turn_on,
        turn_off=_turn_off,
    )


# ---------------------------------------------------------------------------
# Dome channel factory
# ---------------------------------------------------------------------------


def _cover_shutter_status(state: Any) -> int:
    """ASCOM ShutterStatus of a Home Assistant cover state.

    The position decides, not the HA state text: HA reports a cover that
    stands halfway as "open", but for an observatory a roof that is neither
    on its open nor on its closed limit is not safe to call open or closed
    (ShutterStatus "error"). A cover without a position only knows
    open / closed.
    """
    if state is None or state.state in ("unavailable", "unknown"):
        return SHUTTER_ERROR
    if state.state == "opening":
        return SHUTTER_OPENING
    if state.state == "closing":
        return SHUTTER_CLOSING

    position = state.attributes.get("current_position")
    if position is not None:
        try:
            position = float(position)
        except (ValueError, TypeError):
            return SHUTTER_ERROR
        if position >= 100:
            return SHUTTER_OPEN
        if position <= 0:
            return SHUTTER_CLOSED
        return SHUTTER_ERROR

    if state.state == "open":
        return SHUTTER_OPEN
    if state.state == "closed":
        return SHUTTER_CLOSED
    return SHUTTER_ERROR


def _build_open_guard(hass: HomeAssistant, safety_entity: str) -> Callable[[], str | None]:
    """Allow opening the roof only while the safety entity is ``off`` (the device class safety: on is unsafe).

    Anything else keeps the roof closed: ``on``, but also ``unavailable``, ``unknown``, a missing
    entity or any other state. A check that cannot tell must not open the roof, and the reason
    reaches the client in the error message. It is read at every command, so a changed option or
    a changed state applies at once.
    """

    def _guard() -> str | None:
        state = hass.states.get(safety_entity)
        if _has_no_value(state):
            return f"{safety_entity} is unavailable, the roof opens only while it reports safe"
        if state.state == "off":
            return None
        if state.state == "on":
            return f"{safety_entity} reports unsafe, the roof opens only while it reports safe"
        return (
            f"{safety_entity} reports '{state.state}', "
            "the roof opens only while it reports safe"
        )

    return _guard


def _build_dome_channel(
    hass: HomeAssistant, cover_entity: str, safety_entity: str = ""
) -> DomeChannel:
    """Create a DomeChannel (shutter only) from a Home Assistant cover entity.

    ``safety_entity`` only goes into the description: the check itself is the open guard.
    """

    async def _get_shutter_status() -> int:
        return _cover_shutter_status(hass.states.get(cover_entity))

    async def _call(service: str) -> None:
        await _call_service(hass, "cover", service, {"entity_id": cover_entity})

    async def _open_shutter() -> None:
        await _call("open_cover")

    async def _close_shutter() -> None:
        await _call("close_cover")

    async def _stop() -> None:
        await _call("stop_cover")

    return DomeChannel(
        name=cover_entity,
        description=(
            f"HA Dome (shutter: {cover_entity}"
            + (f", opens only while {safety_entity} is safe" if safety_entity else "")
            + ")"
        ),
        get_shutter_status=_get_shutter_status,
        open_shutter=_open_shutter,
        close_shutter=_close_shutter,
        stop=_stop,
    )
