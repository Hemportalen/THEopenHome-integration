# core

HTTP settings, recorder and logger, the house mode, the shared notification and the defaults for every package.

| File | What it does |
|---|---|
| [thesmarthome_core.yaml](thesmarthome_core.yaml) | House mode `input_select.thesmarthome_house_mode` (home, away, night, vacation), switched to night and back at set times and by the alarm. `script.thesmarthome_notify` notifies in Home Assistant, to notify entities with the label `thesmarthome_notify` and to an optional notify action. `sensor.thesmarthome_defaults` records which packages have set their default helper values. |

`trusted_networks` for the panels is set in `configuration.yaml`, because Home Assistant does not read `auth_providers` from a package. It uses `panel_network` from `secrets.yaml`.
