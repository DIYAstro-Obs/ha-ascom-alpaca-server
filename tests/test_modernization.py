"""Block 6 (2026-12-06): runtime data, diagnostics, the device of the sensors and the DeviceInfo dataclass."""

import asyncio
import importlib
import json
import pathlib
import types

import ha_stubs
from ha_stubs import FakeHass

const = importlib.import_module("ascom_alpaca_server.const")
alpaca_const = importlib.import_module("ascom_alpaca_server.alpaca.const")
data_module = importlib.import_module("ascom_alpaca_server.data")
diagnostics = importlib.import_module("ascom_alpaca_server.diagnostics")
ha_bridge = importlib.import_module("ascom_alpaca_server.ha_bridge")
registry_module = importlib.import_module("ascom_alpaca_server.alpaca.device_registry")
sensor = importlib.import_module("ascom_alpaca_server.sensor")
COMPONENT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "ascom_alpaca_server"

OPTIONS = {"observing_conditions": {"temperature": ["sensor.t"], "humidity": ["sensor.h"]}}


def loaded_entry():
    hass = FakeHass()
    hass.states.set("sensor.t", "20")
    hass.states.set("sensor.h", "50")
    registry = registry_module.AlpacaDeviceRegistry("test")
    derived = ha_bridge.rebuild_devices(registry, hass, OPTIONS)

    async def handler(action, params):
        return {"Value": True}

    registry.register_device("SafetyMonitor", "Safety", handler)
    runtime = data_module.ServerRuntimeData(
        registry=registry,
        server=types.SimpleNamespace(),
        port=5555,
        discovery=True,
        derived=derived,
        derived_flags=derived.flags,
    )
    entry = types.SimpleNamespace(
        entry_id="E", data={"alpaca_port": 5555, "alpaca_discovery": True}, options=OPTIONS, runtime_data=runtime
    )
    return hass, entry


def test_the_diagnostics_show_settings_devices_and_computed_values():
    hass, entry = loaded_entry()
    result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(hass, entry))
    json.dumps(result)  # can be downloaded

    assert result["server"] == {"port": 5555, "discovery": True}
    assert result["options"] == OPTIONS
    assert result["computed"] == {"dew_point": True, "dew_point_spread": True}
    devices = {(d["device_type"].lower(), d["external"]) for d in result["devices"]}
    assert ("safetymonitor", True) in devices
    assert ("observingconditions", False) in devices
    assert all(isinstance(d["connected_clients"], int) for d in result["devices"])


def test_the_sensors_belong_to_a_service_device_with_its_version():
    _, entry = loaded_entry()
    entity = sensor.ComputedDewPointSensor(entry, entry.runtime_data)
    info = entity.device_info
    assert isinstance(info, ha_stubs.DeviceInfo)
    assert info.identifiers == {(const.DOMAIN, "E")}
    assert info.entry_type == "service"
    assert info.sw_version == alpaca_const.SERVER_VERSION
    assert sensor.DewPointSpreadSensor(entry, entry.runtime_data).device_info == info


def test_the_sensors_have_no_limit_on_parallel_updates():
    assert sensor.PARALLEL_UPDATES == 0


def test_a_new_mapping_reaches_the_sensors_through_the_runtime_data():
    hass, entry = loaded_entry()
    entity = sensor.DewPointSpreadSensor(entry, entry.runtime_data)
    asyncio.run(entity.async_update())
    assert entity._attr_native_value == 10.7

    hass.states.set("sensor.d", "10")
    options = {"observing_conditions": {"temperature": ["sensor.t"], "dewpoint": ["sensor.d"]}}
    entry.runtime_data.derived = ha_bridge.rebuild_devices(entry.runtime_data.registry, hass, options)
    asyncio.run(entity.async_update())
    assert entity._attr_native_value == 10.0


def test_nothing_keeps_entry_data_in_hass_data():
    """The entry's data lives in entry.runtime_data; hass.data only holds the public API for Safety."""
    for path in COMPONENT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "hass.data[DOMAIN]" not in text and "hass.data.setdefault(DOMAIN" not in text, path.name


def test_the_sensors_take_their_names_and_icons_from_the_translations():
    _, entry = loaded_entry()
    assert sensor.ComputedDewPointSensor(entry, entry.runtime_data).name == "Dew Point"
    assert sensor.DewPointSpreadSensor(entry, entry.runtime_data).name == "Dew Point Spread"
    for path in COMPONENT.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "_attr_name" not in text and "_attr_icon" not in text, path.name
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))["entity"]
    entities = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))["entity"]
    for platform, keys in icons.items():
        assert set(keys) <= set(entities[platform]), platform
