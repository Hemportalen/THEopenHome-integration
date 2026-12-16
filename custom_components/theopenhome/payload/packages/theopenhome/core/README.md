# core

HTTP settings, recorder and logger, the house mode, the shared notification and the defaults for every package.

| File | What it does |
|---|---|
| [theopenhome_core.yaml](theopenhome_core.yaml) | House mode `input_select.theopenhome_house_mode` (home, away, night, vacation), switched to night and back at set times and by the alarm. `script.theopenhome_notify` notifies in Home Assistant, to notify entities with the label `theopenhome_notify` and to an optional notify action. `sensor.theopenhome_defaults` records which packages have set their default helper values. |

`trusted_networks` for the panels is set in `configuration.yaml`, because Home Assistant does not read `auth_providers` from a package. It uses `panel_network` from `secrets.yaml`.
