# ASCOM Alpaca Server for Home Assistant

**ASCOM Alpaca Server** is a Home Assistant integration that acts as an ASCOM Alpaca server. It allows astronomy software (such as N.I.N.A., Sequence Generator Pro, or Stellarium) to interact with Home Assistant entities as if they were native ASCOM devices.

![Alpaca Server Logo](custom_components/ascom_alpaca_server/brand/icon@2x.png)

> [!CAUTION]
> **AS-IS / EXPERIMENTAL**
> This project is provided "as-is" without any warranty. It has not yet been tested in a real-life observatory environment. Use it at your own risk.
>
> The project is **under active development**: breaking changes are possible and even likely. Options, entity names and IDs, and the interface between the integrations may change from one version to the next, and you may have to set things up again. Testing is very welcome! Please report any bugs by opening an [issue](https://github.com/DIYAstro-Obs/ha-ascom-alpaca-server/issues). Contributions are also highly appreciated.

This project is not affiliated with or endorsed by the ASCOM Initiative.

## Features

- **ASCOM Alpaca Server**: Implements the Alpaca protocol to expose HA entities via network.
- **Discovery**: Supports Alpaca UDP discovery (optional/configurable).
- **Supported Device Types**:
  - **Switch**: Map multiple HA `switch`, `input_boolean`, `light` or `fan` entities to an Alpaca Switch device. Each switch needs its own, unique name.
  - **ObservingConditions**: Map HA `sensor` and `weather` entities to astronomical metrics (Temperature, Humidity, Pressure, Wind, etc.). Supports **Multi-Entity Fallback**: assign multiple sensors to one metric; the first available/valid sensor will be used. Values are converted to ASCOM units (°C, hPa, m/s, mm/h) based on each entity's `unit_of_measurement`.
  - **CoverCalibrator**: Map HA `light`, `switch`, or `number` entities to control a flat panel/calibrator. Supports flexible on/off and brightness control mapping. With a `number` entity, `MaxBrightness` is taken from the entity's `max` attribute; lights and switches use 0–255. `CalibratorOn` with a brightness outside 0 to `MaxBrightness` is refused with `InvalidValue` (`0x401`), as ASCOM requires.
  - **Dome** (roll-off roof): Map one HA `cover` entity to an Alpaca Dome that only has a shutter (`OpenShutter`, `CloseShutter`, `AbortSlew`, `ShutterStatus`; no azimuth, altitude, slaving or park). ASCOM has no "observatory" device type: a roll-off roof is a Dome. See "Dome (roll-off roof)" below.
- **Standalone Alpaca Logic**: The core Alpaca protocol implementation is separated from the Home Assistant bridge, making it robust and modular.

## Installation

<!-- ha-marketplace:exclude-start -->
The integration is installed manually. It is not offered in the Home Assistant Marketplace (the successor of HACS) for now.

1. Download this repository (**Code** -> **Download ZIP**) and unpack it.
2. Copy the `custom_components/ascom_alpaca_server` folder into the `custom_components` folder of your Home Assistant configuration (next to `configuration.yaml`; create `custom_components` if it does not exist).
3. Restart Home Assistant.

To update, replace the folder with the new version and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

Then go to **Settings -> Devices & Services -> Add Integration** and search for **ASCOM Alpaca Server**.

## Configuration

The integration is configured entirely through the Home Assistant UI. Use the **Options** menu of the integration to:
- Set the Alpaca Listen Port (default 5555). The dialog refuses a port that another program uses; if the port is taken when Home Assistant starts, the integration says so and tries again later.
- Enable/Disable UDP Discovery.
- Map HA entities to Alpaca device types. A new mapping applies at once, without restarting the server: connected clients stay connected. Only a changed port or discovery setting restarts the Alpaca server (clients have to connect again).

The user interface is English only; the project does not provide translations.

## Dome (roll-off roof)

In the options menu choose **Map Dome (roll-off roof)** and select the `cover` entity of the roof, for example the `Observatory Roof` cover of an [ESPHome RoRo controller](https://github.com/DIYAstro-Obs/esphome-roro). Astronomy software then sees a Dome with a shutter. `OpenShutter`, `CloseShutter` and `AbortSlew` call `cover.open_cover`, `cover.close_cover` and `cover.stop_cover` and return at once; the client polls `ShutterStatus` until the roof stands.

`ShutterStatus` follows the cover:

| Cover | ShutterStatus |
|-------|---------------|
| `opening` / `closing` | 2 Opening / 3 Closing |
| position 100 % | 0 Open |
| position 0 % | 1 Closed |
| standing halfway (idle, position between 0 and 100) | 4 Error |
| `unavailable`, `unknown`, entity missing | 4 Error |
| cover without a position: `open` / `closed` | 0 Open / 1 Closed |

The position decides, not the state text: Home Assistant reports a cover that stands halfway as `open`, but a roof that is neither on its open nor on its closed limit must not be reported as open. The Dome has no park (`CanPark` is false) and is not slaved to a mount.

A command that the cover accepts but does not carry out (for example a locked E-STOP in the firmware) is not an Alpaca error, the shutter status simply stays as it is. If Home Assistant itself refuses the command, the client gets an error with the reason. For safety decisions use a SafetyMonitor ([ASCOM Alpaca Safety](https://github.com/DIYAstro-Obs/ha-ascom-alpaca-safety)) as well.

### Read-only (status only)

When Home Assistant itself controls the roof (for example an automation that opens and closes it) and the astronomy software should only show whether it is open or closed, switch on **Read-only (status only)** in the same options step. The status stays readable, but `OpenShutter`, `CloseShutter` and `AbortSlew` are refused with the ASCOM error `InvalidOperation` (0x40B) and the message that the roof is controlled by Home Assistant. The cover is not touched. The option is off by default.

`CanSetShutter` stays true on purpose: N.I.N.A. does not read the shutter status of a Dome that says it cannot set the shutter (it shows "none"). Leave out the sequence instructions that open or close the dome shutter in that case, they would report the error.

### Open only while safe

Select a **Safety entity** in the same options step and the astronomy software can open the roof only while that entity reports safe. Choose a `binary_sensor` of the device class `safety`, for example `Observatory Safety` of [ASCOM Alpaca Safety](https://github.com/DIYAstro-Obs/ha-ascom-alpaca-safety). By the Home Assistant convention for that device class **on means unsafe**, so `OpenShutter` goes through only while the entity is `off`. In every other case it is refused with the ASCOM error `InvalidOperation` (0x40B) and a message that names the entity and its state: `on` (unsafe), `unavailable`, `unknown`, any other state, or an entity that does not exist (any more). A check that cannot tell keeps the roof closed. The state is read at every command.

`CloseShutter` and `AbortSlew` are never refused (closing is the safe direction) and the shutter status stays readable. The field is empty by default: there is no check and the commands behave as without the option. With **Read-only** switched on the commands are refused before this check is made.

The check protects only the way through the Alpaca server (astronomy software, server, cover). It does not stop a button or an automation in Home Assistant, or the controller itself, from opening the roof.

## Security

The Alpaca protocol has **no login**. Everyone who can reach the port of the server (default 5555) can read and use every mapped device: switch the switches, move the roof, turn the flat panel on. Therefore:

- Run the server only in a network you trust and never forward its port to the internet.
- Use a firewall or a separate VLAN if other devices or guests share the network.
- Commands need PUT (see below), which stops a link or a form on a web page from triggering them. It is **not** a protection against a computer in the network that sends PUT requests on purpose.
- **Requests of web pages are refused** (HTTP 403): a browser marks every request that a script of a page sends (headers `Origin` or `Sec-Fetch-Site`), astronomy software does not. This stops a page on the internet that makes the browser of a computer in your network talk to the server (DNS rebinding) and could otherwise send PUT requests. Typing an address of the server into the address bar still works, for example to look at `/management/v1/configureddevices`.
- The roof has its own protection in its firmware and in the safety monitor: do not rely on the Alpaca server alone to keep it closed.

## ObservingConditions from a weather entity

An ObservingConditions property can come from a `sensor` entity (one value per entity, for example a weather station) or from a `weather` entity (for example `weather.home` of Met.no, OpenWeatherMap or the DWD). The state of a weather entity is the weather condition, its values are attributes; the server reads the attribute that belongs to the property and converts it with the unit that the weather entity reports (`temperature_unit`, `pressure_unit`, `wind_speed_unit`):

| ObservingConditions property | Attribute of the weather entity |
|---|---|
| Temperature | `temperature` |
| DewPoint | `dew_point` |
| Humidity | `humidity` |
| Pressure | `pressure` |
| WindSpeed | `wind_speed` |
| WindGust | `wind_gust_speed` |
| WindDirection | `wind_bearing` (degrees or a compass point such as `NNE`) |
| CloudCover | `cloud_coverage` |

A weather entity has nothing for the other properties (RainRate, SkyBrightness, SkyQuality, SkyTemperature, StarFWHM): use sensors there. You can mix both for one property; the first entity that has a value answers, the others are the fallback. The values of an online weather service are a forecast model for your region, not a measurement at the observatory: a local sensor is better where it matters.

## Computed values: dew point and dew point spread

The server computes two values from the ObservingConditions mapping, so that they are there whatever the sources are (sensors or a weather entity):

- **Dew point.** If temperature and humidity are mapped but **no dew point**, the server computes it (Magnus formula, accurate to about 0.4 °C between -45 and 60 °C, humidity above 0 and up to 100 %). It answers as the ASCOM property `DewPoint`, and the description of the device marks it as `dewpoint (computed)`. A dew point that you map always wins.
- **Dew point spread.** With a temperature and a dew point (mapped or computed) the server computes temperature minus dew point in °C. A small spread means that dew forms on cold optics and mirrors.

Where you find them:

| | Home Assistant | Alpaca |
|---|---|---|
| Dew point (computed) | sensor **Dew Point** (only while it is computed) | property `DewPoint` |
| Dew point spread | sensor **Dew Point Spread** | custom action `DewPointSpread` |

- The sensors read their value once a minute and are `unavailable` while a source has no value. Use them in dashboards or in a Safety rule (for example the spread `<` 2).
- A sensor exists only while its value can be computed. A new mapping that makes one appear or disappear (for example mapping a dew point of your own) reloads the integration once, which restarts the Alpaca server; every other new mapping is applied at once.
- The action is listed in `SupportedActions` and is a command (PUT only): `PUT /api/v1/observingconditions/0/action` with the fields `Action=DewPointSpread` and `Parameters=` answers the spread as text with one decimal, for example `"3.4"`. An unknown action name gives the ASCOM error `0x40C`, a spread without a value `0x402`. As far as we know N.I.N.A. does not call custom actions; it has temperature and dew point as standard values and can form the difference itself.

## Behaviour of the Alpaca API

- **Commands need PUT.** `OpenShutter`, `CloseShutter`, `AbortSlew`, `SetSwitch`, `SetSwitchValue`, `CalibratorOn`, `CalibratorOff`, the custom `Action` and the other commands that change something are refused with HTTP 400 when they come as GET or POST. Astronomy software uses PUT; a link or a form on a web page opened in the browser of a computer in your network cannot trigger them. Opening such an address in the browser address bar no longer moves the roof.
- **Commands wait for Home Assistant.** `OpenShutter`, `SetSwitch`, `CalibratorOn` and the others return when the Home Assistant service has finished (after 10 seconds at the latest). If the service fails, the client gets an ASCOM error (`0x500`) with the reason instead of a success.
- **An entity without a value is not "off".** A switch whose entity is `unavailable` or `unknown` answers `GetSwitch` with an error (`0x500`), not with `false`. A flat panel in that state reports `CalibratorState` Unknown and no brightness. An ObservingConditions sensor without a value answers with `ValueNotSet` (`0x402`), so clients show "no value" instead of hiding the property as "not implemented".
- **`TimeSinceLastUpdate`** is the time since the sensor last reported (not since its value last changed). It is an error (`ValueNotSet`) when no mapped sensor has a value.
- The names of the switches are set in Home Assistant, `SetSwitchName` answers "not implemented".

## For Integration Developers

Other Home Assistant integrations can publish their own devices through ASCOM Alpaca Server. While the server is running, it exposes a registration function under `hass.data["ascom_alpaca_server_api"]`:

```python
api = hass.data.get("ascom_alpaca_server_api")
if api is not None and "async_register_device" in api:
    unregister = await api["async_register_device"](
        device_type="SafetyMonitor",
        device_name="My Device",
        handler=handle_alpaca_request,
    )
```

The `handler` is an `async` function `(action: str, params: dict) -> dict`. It returns a dict with the Alpaca `Value` and, in case of an error, `ErrorNumber` and `ErrorMessage`. The returned `unregister()` callback removes the device again.

What the server does for every device, so that a handler does not have to:

- **`Connected`** is kept per client (`ClientID`) by the server and never reaches the handler. A GET tells whether the client of the request has connected, a PUT connects or disconnects it, so a second client that disconnects does not disconnect the first one. Requests without a `ClientID` count as client 0. The server does not refuse other requests of a client that has not connected.
- **UniqueID**: every device has a GUID that depends only on the server and on the device (type and name for a registered device), not on its device number. The same device keeps its ID after every restart, and two Home Assistant servers do not share IDs. Clients keep the ID in their profiles.
- **Registering again**: a device that registers under the same type and name as an earlier one replaces it and keeps its number.
- **HTTP status**: a request that was understood gets **200**; an exception of the device (not implemented, invalid value, ...) is the `ErrorNumber` in the JSON body, which the client raises as the matching ASCOM exception. A handler that did not understand the request (unknown action, missing or malformed parameter) returns `"HttpStatus": 400`: the server answers 400 with the `ErrorMessage` as plain text. An exception in the handler is answered with 500 and a text. A request for a device that does not exist is 400.

[ASCOM Alpaca Safety](https://github.com/DIYAstro-Obs/ha-ascom-alpaca-safety) uses this API to expose its `SafetyMonitor`.

<!-- ha-marketplace:exclude-start -->
## Development

The project is structured with a strict separation between:
- `alpaca/`: Standalone Alpaca protocol implementation (handlers, server, discovery).
- `ha_bridge.py`: The bridge layer connecting Home Assistant's state engine and services to the Alpaca logic.
- `config_flow.py`: UI configuration and entity mapping logic.

Run the unit tests with `python -m pytest`. Only `pytest` is required; Home Assistant is stubbed (see `tests/ha_stubs.py`).

## Development Deployment

`deploy.ps1` copies the integration to `/config/custom_components/` on your Home Assistant via SCP and restarts Home Assistant Core. Copy `deployconf` to `deployconf.secrets` (ignored by git) and set:

| Key | Purpose |
|-----|---------|
| `SSH_URL` | Host or `host:port` of the SSH add-on (required, port defaults to 22) |
| `SSH_USER` | SSH user (default `root`) |
| `SSH_PW` | Optional SSH password. Stored in plain text, so use it only for test systems. Leave empty to be asked on every deploy. |

`HA_URL` and `HA_TOKEN` may stay in the file, but `deploy.ps1` does not use them.

Run `.\deploy.ps1 -DryRun` first: it prints the target (`user@host:port`), the auth mode and the planned steps without connecting.
<!-- ha-marketplace:exclude-end -->
