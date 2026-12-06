# ASCOM Alpaca Server

@docs/ha-integration-guidelines.md

## This project

- **Domain:** `ascom_alpaca_server` · `integration_type: hub` · `iot_class: local_push`
- **Purpose:** Runs an ASCOM Alpaca server inside Home Assistant (default port 5555, optional UDP discovery) and
  exposes HA entities as Alpaca devices for astronomy software: Switch, ObservingConditions (with multi-entity
  fallback and unit conversion), CoverCalibrator, Dome (roll-off roof, shutter only; optional read-only or
  "open only while safe").
- **Layout:** `alpaca/` is the protocol implementation, kept free of Home Assistant (server, device registry,
  models, one handler per device type). `ha_bridge.py` connects it to HA; `derived.py` computes dew point and spread;
  `unit_conversion.py`, `validation.py`.
- **Platforms:** sensor (`PLATFORMS` in `const.py`).
- **Minimum HA:** 2026.2.0 (`hacs.json`) · **Python:** 3.14
- **Protocol:** answers must follow the ASCOM Alpaca specification (HTTP status, `ErrorNumber`/`ErrorMessage`,
  `ClientID`/`ClientTransactionID`, per-client `Connected`). Clients store the `UniqueID`s of devices in their profiles:
  they must not change.
- **Security:** Alpaca has no login (README, "Security"); commands need PUT. Never weaken that, e.g. by accepting
  commands via GET or by any change that makes the roof (Dome) easier to open.

## Commands

```powershell
py -3.14 -m pytest           # unit tests (stubs, no HA needed)
.\deploy.ps1 -DryRun         # show the deploy, change nothing
.\deploy.ps1                 # deploy to the test HA and restart it (only when asked)
```

## Public interface for other integrations

`hass.data["ascom_alpaca_server_api"]` (`ALPACA_SERVER_API_KEY`) offers `async_register_device(device_type,
device_name, handler)` and returns an `unregister()` callback; documented in the README under
"For Integration Developers". **ASCOM Alpaca Safety** depends on it. Keep it backwards compatible; a breaking change
needs the author's OK, a matching Safety release and a note in both release notes.

## Deviations from the guidelines

- Runtime data is in `hass.data[DOMAIN][entry.entry_id]`, not in `entry.runtime_data`. The `hass.data` key of the
  public API above is intended and stays.
- `SERVER_VERSION` in `alpaca/const.py` repeats the version: bump it with `manifest.json`.

## Open modernization

- [ ] GitHub releases (none yet; the author publishes them). Needed before any Marketplace distribution.
- [ ] Check the first runs of `.github/workflows/hassfest.yaml` and `validate.yaml` (hacs/action) on GitHub and
      fix what they report. `tests/test_manifest.py` covers the manifest rules locally.
- [ ] Move the per-entry data to `entry.runtime_data`.
- [ ] Add `diagnostics.py` (port, discovery, mapped entities and registered devices).
