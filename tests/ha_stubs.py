"""Minimal stand-ins for the Home Assistant modules the integration imports.

The tests exercise the Alpaca logic without a Home Assistant installation:
only ``pytest`` is needed. Importing this module installs the stubs and puts
``custom_components`` on ``sys.path``.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

CUSTOM_COMPONENTS = Path(__file__).resolve().parents[1] / "custom_components"


def _mod(name: str, **attrs) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module
    return module


class FakeState:
    def __init__(self, entity_id, state, attributes=None):
        self.entity_id = entity_id
        self.state = state
        self.attributes = attributes or {}
        self.name = self.attributes.get("friendly_name") or entity_id
        self.last_updated = datetime.now(timezone.utc)
        self.last_reported = self.last_updated


class FakeStates:
    def __init__(self):
        self._states = {}

    def set(self, entity_id, state, attributes=None):
        self._states[entity_id] = FakeState(entity_id, state, attributes)

    def get(self, entity_id):
        return self._states.get(entity_id)


class HomeAssistantError(Exception):
    def __init__(self, *args, translation_domain=None, translation_key=None, translation_placeholders=None):
        super().__init__(*args)
        self.translation_domain = translation_domain
        self.translation_key = translation_key
        self.translation_placeholders = translation_placeholders


class ConfigEntryNotReady(HomeAssistantError):
    pass


class DeviceInfo:
    """Like the dataclass of Home Assistant 2026.11: keywords only, known fields only, no access like a dict."""

    FIELDS = frozenset({
        "configuration_url", "connections", "entry_type", "hw_version", "identifiers", "manufacturer", "model",
        "model_id", "name", "serial_number", "suggested_area", "sw_version", "translation_key",
        "translation_placeholders", "via_device",
    })

    def __init__(self, **fields):
        unknown = set(fields) - self.FIELDS
        if unknown:
            raise TypeError(f"DeviceInfo got unknown fields {sorted(unknown)}")
        self.__dict__.update(fields)

    def __eq__(self, other):
        return isinstance(other, DeviceInfo) and vars(self) == vars(other)


class FakeServices:
    """Records service calls instead of executing them (or fails, or hangs, on request)."""

    def __init__(self):
        self.calls = []
        self.error = None  # raised by every call
        self.delay = 0  # seconds every call takes
        self.blocking = []  # the blocking argument of every call

    async def async_call(self, domain, service, data=None, blocking=False, **kwargs):
        self.blocking.append(blocking)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        self.calls.append((domain, service, dict(data or {})))


class FakeRegistryEntry:
    def __init__(self, entity_id, unique_id):
        self.entity_id = entity_id
        self.unique_id = unique_id


class FakeEntityRegistry:
    """The entity registry: a list of entries of one config entry."""

    def __init__(self):
        self.entries = []
        self.removed = []

    def async_remove(self, entity_id):
        self.removed.append(entity_id)
        self.entries = [e for e in self.entries if e.entity_id != entity_id]


class FakeBus:
    """Records the listeners; ``fire`` runs them like Home Assistant's event bus."""

    def __init__(self):
        self.listeners = []  # [event, callback, removed]

    def async_listen(self, event, cb):
        item = [event, cb, False]
        self.listeners.append(item)

        def remove():
            item[2] = True

        return remove

    def active(self, event):
        return [cb for name, cb, removed in self.listeners if name == event and not removed]

    async def fire(self, event, data=None):
        for cb in self.active(event):
            result = cb(types.SimpleNamespace(event_type=event, data=data or {}))
            if asyncio.iscoroutine(result):
                await result


class FakeHass:
    def __init__(self):
        self.states = FakeStates()
        self.services = FakeServices()
        self.entity_registry = FakeEntityRegistry()
        self.bus = FakeBus()


def install() -> None:
    if "homeassistant" in sys.modules:
        return

    ha = _mod("homeassistant")
    _mod("homeassistant.config_entries", ConfigEntry=object)
    _mod("homeassistant.core", HomeAssistant=object, Event=object)
    _mod(
        "homeassistant.const",
        EVENT_HOMEASSISTANT_STOP="homeassistant_stop",
        UnitOfTemperature=types.SimpleNamespace(CELSIUS="°C"),
    )

    async def async_get_instance_id(hass):
        return "test-instance"

    helpers = _mod("homeassistant.helpers")
    helpers.instance_id = _mod("homeassistant.helpers.instance_id", async_get=async_get_instance_id)
    helpers.device_registry = _mod(
        "homeassistant.helpers.device_registry",
        DeviceInfo=DeviceInfo,
        DeviceEntryType=types.SimpleNamespace(SERVICE="service"),
    )
    helpers.entity_platform = _mod(
        "homeassistant.helpers.entity_platform", AddConfigEntryEntitiesCallback=object
    )
    helpers.entity_registry = _mod(
        "homeassistant.helpers.entity_registry",
        async_get=lambda hass: hass.entity_registry,
        async_entries_for_config_entry=lambda registry, entry_id: list(registry.entries),
    )

    class SensorEntity:
        _platform = "sensor"

        @property
        def unique_id(self):  # like Home Assistant's Entity
            return getattr(self, "_attr_unique_id", None)

        @property
        def name(self):
            """Like Home Assistant: _attr_name if set, otherwise the translated name of the translation key."""
            if hasattr(self, "_attr_name"):
                return self._attr_name
            key = getattr(self, "_attr_translation_key", None)
            if key is None:
                return None
            domain = type(self).__module__.split(".")[0]
            strings = json.loads((CUSTOM_COMPONENTS / domain / "strings.json").read_text(encoding="utf-8"))
            template = strings["entity"][self._platform][key]["name"]
            return template.format(**(getattr(self, "_attr_translation_placeholders", None) or {}))

        @property
        def device_info(self):
            return getattr(self, "_attr_device_info", None)

    components = _mod("homeassistant.components")
    components.sensor = _mod(
        "homeassistant.components.sensor",
        SensorEntity=SensorEntity,
        SensorDeviceClass=types.SimpleNamespace(TEMPERATURE="temperature"),
        SensorStateClass=types.SimpleNamespace(MEASUREMENT="measurement"),
    )
    ha.components = components
    _mod(
        "homeassistant.exceptions",
        HomeAssistantError=HomeAssistantError,
        ConfigEntryNotReady=ConfigEntryNotReady,
    )
    util = _mod("homeassistant.util")
    util.dt = _mod(
        "homeassistant.util.dt", utcnow=lambda: datetime.now(timezone.utc)
    )
    ha.util = util
    _mod("aiohttp", web=MagicMock())

    sys.path.insert(0, str(CUSTOM_COMPONENTS))


install()
