"""Tests for the fixes of the review of 2026-12-06: the port after a failed setup, the stop of Home Assistant,
stop() twice, the access log and requests of web pages (DNS rebinding)."""

import asyncio
import importlib
import types

import pytest

from ha_stubs import FakeHass
from test_protocol import FakeRequest, alpaca  # noqa: F401  (alpaca is a fixture)

integration = importlib.import_module("ascom_alpaca_server")
const = importlib.import_module("ascom_alpaca_server.const")
server_module = importlib.import_module("ascom_alpaca_server.alpaca.server")
registry_module = importlib.import_module("ascom_alpaca_server.alpaca.device_registry")


class RecordingServer:
    """Stands for the HTTP server: records start and stop."""

    instances = []

    def __init__(self, registry, port, discovery):
        self.started = self.stopped = 0
        RecordingServer.instances.append(self)

    async def start(self):
        self.started += 1

    async def stop(self):
        self.stopped += 1


def setup_entry(monkeypatch, forward_error=None):
    RecordingServer.instances.clear()
    monkeypatch.setattr(integration, "AlpacaServer", RecordingServer)
    hass = FakeHass()
    hass.data = {}
    unload_callbacks = []

    async def async_forward_entry_setups(entry, platforms):
        if forward_error is not None:
            raise forward_error

    async def async_unload_platforms(entry, platforms):
        return True

    hass.config_entries = types.SimpleNamespace(
        async_forward_entry_setups=async_forward_entry_setups,
        async_unload_platforms=async_unload_platforms,
    )
    entry = types.SimpleNamespace(
        entry_id="E",
        options={},
        data={"alpaca_port": 5555, "alpaca_discovery": False},
        async_on_unload=unload_callbacks.append,
        add_update_listener=lambda listener: (lambda: None),
    )
    return hass, entry, unload_callbacks


# ---- S2: a setup that fails after the server started frees the port -----------------------------------------
def test_a_failed_setup_after_the_start_stops_the_server(monkeypatch):
    hass, entry, _ = setup_entry(monkeypatch, forward_error=RuntimeError("platform failed"))

    with pytest.raises(RuntimeError):
        asyncio.run(integration.async_setup_entry(hass, entry))

    [server] = RecordingServer.instances
    assert server.started == 1
    assert server.stopped == 1, "the port has to be free for the next try"
    assert "E" not in hass.data[const.DOMAIN]


def test_a_successful_setup_keeps_the_server_running(monkeypatch):
    hass, entry, _ = setup_entry(monkeypatch)
    assert asyncio.run(integration.async_setup_entry(hass, entry)) is True
    [server] = RecordingServer.instances
    assert server.stopped == 0


# ---- S1: the server stops with Home Assistant ----------------------------------------------------------------
def test_the_server_stops_when_home_assistant_stops(monkeypatch):
    hass, entry, _ = setup_entry(monkeypatch)
    asyncio.run(integration.async_setup_entry(hass, entry))
    [server] = RecordingServer.instances

    asyncio.run(hass.bus.fire("homeassistant_stop"))
    assert server.stopped == 1


def test_unloading_removes_the_stop_listener(monkeypatch):
    hass, entry, unload_callbacks = setup_entry(monkeypatch)
    asyncio.run(integration.async_setup_entry(hass, entry))
    assert hass.bus.active("homeassistant_stop")

    for cancel in unload_callbacks:  # what Home Assistant does on unload
        cancel()
    assert hass.bus.active("homeassistant_stop") == []


# ---- S3/S4: stop() twice, no access log --------------------------------------------------------------------------
class FakeRunner:
    instances = []

    def __init__(self, app, access_log=...):
        self.access_log = access_log
        self.cleanups = 0
        FakeRunner.instances.append(self)

    async def setup(self):
        pass

    async def cleanup(self):
        self.cleanups += 1


class FakeSite:
    def __init__(self, runner, host, port):
        self.stops = 0

    async def start(self):
        pass

    async def stop(self):
        self.stops += 1


@pytest.fixture
def fake_web(monkeypatch):
    FakeRunner.instances.clear()
    app = types.SimpleNamespace(
        router=types.SimpleNamespace(add_get=lambda *a: None, add_route=lambda *a: None)
    )
    monkeypatch.setattr(
        server_module,
        "web",
        types.SimpleNamespace(Application=lambda: app, AppRunner=FakeRunner, TCPSite=FakeSite),
    )


def test_stop_twice_cleans_up_once(fake_web):
    server = server_module.AlpacaServer(registry_module.AlpacaDeviceRegistry(), 5555, discovery_enabled=False)
    asyncio.run(server.start())
    site = server._site
    asyncio.run(server.stop())
    asyncio.run(server.stop())  # the stop of Home Assistant after an unload, for example
    [runner] = FakeRunner.instances
    assert runner.cleanups == 1
    assert site.stops == 1


def test_the_access_log_is_off(fake_web):
    server = server_module.AlpacaServer(registry_module.AlpacaDeviceRegistry(), 5555, discovery_enabled=False)
    asyncio.run(server.start())
    [runner] = FakeRunner.instances
    assert runner.access_log is None


# ---- SEC1: requests of web pages are refused ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "http://10.0.0.5:5555"},  # DNS rebinding: the page believes it is this server
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
def test_a_command_of_a_web_page_is_refused_and_never_reaches_the_device(alpaca, headers):
    calls = alpaca.register({"Value": None}, device_type="dome")
    response = alpaca.send("/api/v1/dome/0/openshutter", "PUT", headers=headers)
    assert response.status == 403
    assert calls == []


def test_a_read_of_a_web_page_is_refused(alpaca):
    calls = alpaca.register({"Value": True})
    response = alpaca.send("/api/v1/safetymonitor/0/issafe", headers={"Sec-Fetch-Site": "same-origin"})
    assert response.status == 403
    assert calls == []


@pytest.mark.parametrize("headers", [{}, {"Sec-Fetch-Site": "none"}, {"User-Agent": "N.I.N.A."}])
def test_native_clients_and_a_typed_url_are_answered(alpaca, headers):
    calls = alpaca.register({"Value": True})
    response = alpaca.send("/api/v1/safetymonitor/0/issafe", headers=headers)
    assert response.status == 200
    assert calls == ["issafe"]


def test_the_management_api_refuses_a_web_page_too(alpaca):
    request = FakeRequest("/management/v1/configureddevices", headers={"Origin": "http://evil.example"})
    response = asyncio.run(alpaca.server._mgmt_configured_devices(request))
    assert response.status == 403

    request = FakeRequest("/management/v1/configureddevices")
    assert asyncio.run(alpaca.server._mgmt_configured_devices(request)).status == 200
