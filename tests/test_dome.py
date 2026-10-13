"""Dome (roll-off roof from a cover entity): shutter status, commands, capabilities."""

import asyncio
import importlib

import pytest

from ha_stubs import FakeHass

ha_bridge = importlib.import_module("ascom_alpaca_server.ha_bridge")
dome = importlib.import_module("ascom_alpaca_server.alpaca.handlers.dome")
registry_module = importlib.import_module("ascom_alpaca_server.alpaca.device_registry")

COVER = "cover.observatory_roof"


def handler_for(hass, entity=COVER):
    channel = ha_bridge._build_dome_channel(hass, entity)
    return dome.create_dome_handler(channel, device_name="HA Dome")


def call(handler, action, params=None):
    return asyncio.run(handler(action, params or {}))


def status_of(state, attributes=None):
    hass = FakeHass()
    if state is not None:
        hass.states.set(COVER, state, attributes or {})
    return call(handler_for(hass), "shutterstatus")["Value"]


# --- ShutterStatus from the cover state ---------------------------------------------------------
@pytest.mark.parametrize(
    "state, attributes, expected",
    [
        ("open", {"current_position": 100}, dome.SHUTTER_OPEN),
        ("closed", {"current_position": 0}, dome.SHUTTER_CLOSED),
        ("opening", {"current_position": 0}, dome.SHUTTER_OPENING),
        ("closing", {"current_position": 100}, dome.SHUTTER_CLOSING),
        # idle halfway: HA says "open", but the roof is neither open nor closed
        ("open", {"current_position": 50}, dome.SHUTTER_ERROR),
        ("open", {"current_position": 99}, dome.SHUTTER_ERROR),
        ("open", {"current_position": 100.0}, dome.SHUTTER_OPEN),
        ("closed", {"current_position": 0.0}, dome.SHUTTER_CLOSED),
        # a cover without a position knows open / closed only
        ("open", {}, dome.SHUTTER_OPEN),
        ("closed", {}, dome.SHUTTER_CLOSED),
        ("opening", {}, dome.SHUTTER_OPENING),
        ("closing", {}, dome.SHUTTER_CLOSING),
        # not reachable or not known
        ("unavailable", {}, dome.SHUTTER_ERROR),
        ("unknown", {}, dome.SHUTTER_ERROR),
        ("open", {"current_position": "abc"}, dome.SHUTTER_ERROR),
        ("stopped", {}, dome.SHUTTER_ERROR),
    ],
)
def test_shutter_status_follows_the_cover(state, attributes, expected):
    assert status_of(state, attributes) == expected


def test_a_missing_cover_entity_is_an_error():
    assert status_of(None) == dome.SHUTTER_ERROR


def test_the_status_follows_changes_of_the_cover():
    hass = FakeHass()
    handler = handler_for(hass)
    hass.states.set(COVER, "closed", {"current_position": 0})
    assert call(handler, "shutterstatus")["Value"] == dome.SHUTTER_CLOSED
    hass.states.set(COVER, "opening", {"current_position": 0})
    assert call(handler, "shutterstatus")["Value"] == dome.SHUTTER_OPENING
    hass.states.set(COVER, "open", {"current_position": 100})
    assert call(handler, "shutterstatus")["Value"] == dome.SHUTTER_OPEN


# --- commands -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "action, service",
    [("openshutter", "open_cover"), ("closeshutter", "close_cover"), ("abortslew", "stop_cover")],
)
def test_commands_call_exactly_one_cover_service(action, service):
    hass = FakeHass()
    hass.states.set(COVER, "closed", {"current_position": 0})
    result = call(handler_for(hass), action)
    assert result == {"Value": None}
    assert hass.services.calls == [("cover", service, {"entity_id": COVER})]


def test_action_names_are_case_insensitive():
    hass = FakeHass()
    hass.states.set(COVER, "closed", {"current_position": 0})
    handler = handler_for(hass)
    assert call(handler, "ShutterStatus")["Value"] == dome.SHUTTER_CLOSED
    call(handler, "OpenShutter")
    assert hass.services.calls == [("cover", "open_cover", {"entity_id": COVER})]


# --- capabilities: a shutter and nothing else ------------------------------------------------------
def test_only_the_shutter_can_be_set():
    handler = handler_for(FakeHass())
    assert call(handler, "cansetshutter")["Value"] is True
    for action in (
        "canfindhome",
        "canpark",
        "cansetpark",
        "cansetaltitude",
        "cansetazimuth",
        "canslave",
        "cansyncazimuth",
        "athome",
        "atpark",
        "slewing",
        "slaved",
    ):
        assert call(handler, action) == {"Value": False}, action


@pytest.mark.parametrize(
    "action",
    ["altitude", "azimuth", "findhome", "park", "setpark", "slewtoaltitude", "slewtoazimuth", "synctoazimuth"],
)
def test_azimuth_altitude_home_and_park_are_not_implemented(action):
    hass = FakeHass()
    result = call(handler_for(hass), action, {"Azimuth": "10"})
    assert result["ErrorNumber"] == 0x400
    assert hass.services.calls == []


def test_slaving_cannot_be_switched_on_but_off_is_fine():
    handler = handler_for(FakeHass())
    assert call(handler, "slaved", {"Slaved": "false"}) == {"Value": False}
    assert call(handler, "slaved", {"Slaved": "true"})["ErrorNumber"] == 0x400


def test_an_unknown_action_is_an_error():
    assert call(handler_for(FakeHass()), "unknownaction")["ErrorNumber"] == 0x400


# --- common device properties --------------------------------------------------------------------
def test_device_information():
    handler = handler_for(FakeHass())
    assert call(handler, "name")["Value"] == "HA Dome"
    assert COVER in call(handler, "description")["Value"]
    assert call(handler, "interfaceversion")["Value"] == 2
    assert call(handler, "supportedactions")["Value"] == []
    assert call(handler, "driverinfo")["Value"]
    assert call(handler, "driverversion")["Value"]


def test_an_unknown_action_is_a_bad_request():
    assert call(handler_for(FakeHass()), "nonsense")["HttpStatus"] == 400


def test_other_device_types_keep_interface_version_1():
    """common_device_info only changes the version for the handler that asks for it."""
    common = importlib.import_module("ascom_alpaca_server.alpaca.handlers._common")
    assert common.common_device_info("interfaceversion") == {"Value": 1}
    assert common.common_device_info("interfaceversion", 2) == {"Value": 2}


# --- the device in the registry -----------------------------------------------------------------
def devices(options):
    registry = registry_module.AlpacaDeviceRegistry()
    ha_bridge.rebuild_devices(registry, FakeHass(), options)
    return registry


def test_the_dome_exists_only_with_a_cover_entity():
    assert devices({}).get_all_devices() == []
    assert devices({"dome_cover_entity": ""}).get_all_devices() == []

    registry = devices({"dome_cover_entity": COVER})
    [device] = registry.get_all_devices()
    assert (device.device_type, device.device_number, device.device_name) == ("dome", 0, "HA Dome")
    assert device.unique_id == registry.unique_id_for("internal:dome")
    assert device.is_external is False
    assert registry.get_device("dome", 0) is device


# --- read-only: the status can be read, nothing is moved -----------------------------------------
def read_only_handler(hass, entity=COVER):
    channel = ha_bridge._build_dome_channel(hass, entity)
    return dome.create_dome_handler(channel, device_name="HA Dome", read_only=True)


def test_a_read_only_dome_reports_the_status_and_still_says_it_can_set_the_shutter():
    hass = FakeHass()
    hass.states.set(COVER, "open", {"current_position": 100})
    handler = read_only_handler(hass)
    assert call(handler, "shutterstatus")["Value"] == dome.SHUTTER_OPEN
    hass.states.set(COVER, "closed", {"current_position": 0})
    assert call(handler, "shutterstatus")["Value"] == dome.SHUTTER_CLOSED
    # N.I.N.A. does not read the shutter status of a dome that cannot set the shutter (it shows "none")
    assert call(handler, "cansetshutter")["Value"] is True


@pytest.mark.parametrize("action", ["openshutter", "closeshutter", "abortslew", "OpenShutter"])
def test_a_read_only_dome_refuses_the_commands_and_does_not_touch_the_cover(action):
    hass = FakeHass()
    hass.states.set(COVER, "closed", {"current_position": 0})
    result = call(read_only_handler(hass), action)
    assert result["ErrorNumber"] == 0x40B
    assert "read-only" in result["ErrorMessage"]
    assert action in result["ErrorMessage"]
    assert hass.services.calls == []


def test_a_read_only_dome_says_so_in_its_description():
    handler = read_only_handler(FakeHass())
    assert call(handler, "description")["Value"].endswith("(read-only)")
    assert "read-only" not in call(handler_for(FakeHass()), "description")["Value"]


def test_the_dome_is_not_read_only_by_default():
    hass = FakeHass()
    hass.states.set(COVER, "closed", {"current_position": 0})
    handler = ha_bridge.create_dome_handler(ha_bridge._build_dome_channel(hass, COVER), device_name="HA Dome")
    assert call(handler, "openshutter") == {"Value": None}
    assert hass.services.calls == [("cover", "open_cover", {"entity_id": COVER})]


def test_the_read_only_option_of_the_mapping_reaches_the_device():
    registry = devices({"dome_cover_entity": COVER, "dome_read_only": True})
    device = registry.get_device("dome", 0)
    assert asyncio.run(device.handler("openshutter", {}))["ErrorNumber"] == 0x40B

    registry = devices({"dome_cover_entity": COVER, "dome_read_only": False})
    assert asyncio.run(registry.get_device("dome", 0).handler("openshutter", {})) == {"Value": None}


# --- OpenShutter only while the safety entity is safe ---------------------------------------------
SAFETY = "binary_sensor.observatory_safety"


def closed_roof(safety_state):
    """A closed roof; the safety entity has the state (None: there is no such entity)."""
    hass = FakeHass()
    hass.states.set(COVER, "closed", {"current_position": 0})
    if safety_state is not None:
        hass.states.set(SAFETY, safety_state)
    return hass


def guarded_handler(hass, read_only=False):
    channel = ha_bridge._build_dome_channel(hass, COVER, SAFETY)
    guard = ha_bridge._build_open_guard(hass, SAFETY)
    return dome.create_dome_handler(
        channel, device_name="HA Dome", read_only=read_only, open_guard=guard
    )


def test_the_roof_opens_while_the_safety_entity_is_off():
    hass = closed_roof("off")
    assert call(guarded_handler(hass), "openshutter") == {"Value": None}
    assert hass.services.calls == [("cover", "open_cover", {"entity_id": COVER})]


@pytest.mark.parametrize("action", ["openshutter", "OpenShutter"])
def test_the_roof_is_not_opened_while_the_safety_entity_is_on(action):
    hass = closed_roof("on")
    result = call(guarded_handler(hass), action)
    assert result["ErrorNumber"] == 0x40B
    assert result["Value"] is None
    assert action in result["ErrorMessage"]
    assert SAFETY in result["ErrorMessage"]
    assert "unsafe" in result["ErrorMessage"]
    assert hass.services.calls == []


@pytest.mark.parametrize("state", ["unavailable", "unknown", None, "", "maybe"])
def test_a_safety_entity_that_cannot_tell_keeps_the_roof_closed(state):
    hass = closed_roof(state)
    result = call(guarded_handler(hass), "openshutter")
    assert result["ErrorNumber"] == 0x40B
    assert SAFETY in result["ErrorMessage"]
    assert hass.services.calls == []
    if state in ("unavailable", "unknown", None):
        assert "unavailable" in result["ErrorMessage"]


@pytest.mark.parametrize("state", ["on", "unavailable", None])
def test_closing_and_stopping_are_never_guarded(state):
    hass = closed_roof(state)
    handler = guarded_handler(hass)
    assert call(handler, "closeshutter") == {"Value": None}
    assert call(handler, "abortslew") == {"Value": None}
    assert hass.services.calls == [
        ("cover", "close_cover", {"entity_id": COVER}),
        ("cover", "stop_cover", {"entity_id": COVER}),
    ]


def test_the_guard_is_asked_for_opening_only():
    asked = []
    channel = ha_bridge._build_dome_channel(closed_roof(None), COVER)
    handler = dome.create_dome_handler(
        channel, open_guard=lambda: asked.append("asked")  # returns None: allowed
    )
    call(handler, "closeshutter")
    call(handler, "abortslew")
    call(handler, "shutterstatus")
    assert asked == []
    call(handler, "openshutter")
    assert asked == ["asked"]


def test_the_status_stays_readable_whatever_the_safety_entity_says():
    hass = closed_roof("on")
    handler = guarded_handler(hass)
    assert call(handler, "shutterstatus")["Value"] == dome.SHUTTER_CLOSED
    assert call(handler, "cansetshutter")["Value"] is True


def test_the_guard_follows_the_state_at_every_command():
    hass = closed_roof("on")
    handler = guarded_handler(hass)
    assert call(handler, "openshutter")["ErrorNumber"] == 0x40B
    hass.states.set(SAFETY, "off")
    assert call(handler, "openshutter") == {"Value": None}
    hass.states.set(SAFETY, "on")
    assert call(handler, "openshutter")["ErrorNumber"] == 0x40B
    assert hass.services.calls == [("cover", "open_cover", {"entity_id": COVER})]


def test_a_read_only_dome_refuses_before_the_safety_entity_is_asked():
    hass = closed_roof("off")
    result = call(guarded_handler(hass, read_only=True), "openshutter")
    assert result["ErrorNumber"] == 0x40B
    assert "read-only" in result["ErrorMessage"]
    assert hass.services.calls == []


def test_the_description_names_the_safety_entity_only_when_there_is_one():
    hass = closed_roof("off")
    with_check = call(guarded_handler(hass), "description")["Value"]
    assert COVER in with_check and SAFETY in with_check
    assert SAFETY not in call(handler_for(hass), "description")["Value"]


def test_the_safety_option_of_the_mapping_reaches_the_device():
    hass = closed_roof("on")
    registry = registry_module.AlpacaDeviceRegistry()
    ha_bridge.rebuild_devices(
        registry, hass, {"dome_cover_entity": COVER, "dome_safety_entity": SAFETY}
    )
    device = registry.get_device("dome", 0)
    assert asyncio.run(device.handler("openshutter", {}))["ErrorNumber"] == 0x40B
    hass.states.set(SAFETY, "off")
    assert asyncio.run(device.handler("openshutter", {})) == {"Value": None}


@pytest.mark.parametrize("options", [{}, {"dome_safety_entity": ""}])
def test_without_a_safety_entity_there_is_no_check(options):
    # nothing runs into the void: no entity configured means the command goes through as before
    hass = FakeHass()  # not even the safety entity exists
    registry = registry_module.AlpacaDeviceRegistry()
    ha_bridge.rebuild_devices(registry, hass, {"dome_cover_entity": COVER, **options})
    device = registry.get_device("dome", 0)
    assert asyncio.run(device.handler("openshutter", {})) == {"Value": None}
    assert hass.services.calls == [("cover", "open_cover", {"entity_id": COVER})]


def test_a_configured_safety_entity_that_does_not_exist_keeps_the_roof_closed():
    hass = FakeHass()
    registry = registry_module.AlpacaDeviceRegistry()
    ha_bridge.rebuild_devices(
        registry, hass, {"dome_cover_entity": COVER, "dome_safety_entity": SAFETY}
    )
    result = asyncio.run(registry.get_device("dome", 0).handler("openshutter", {}))
    assert result["ErrorNumber"] == 0x40B
    assert "unavailable" in result["ErrorMessage"]
    assert hass.services.calls == []
