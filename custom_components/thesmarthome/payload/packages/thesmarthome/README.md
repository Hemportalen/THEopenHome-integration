# THEsmartHome packages

One folder per function. `configuration.yaml` loads everything under `packages/` with `!include_dir_named packages`, including subfolders.

All THEsmartHome packages live in this `thesmarthome/` folder, so they never collide with your own packages next to it. Each file is prefixed `thesmarthome_`, for example `lighting/thesmarthome_lighting.yaml`, because Home Assistant names each package after its file name.

The [THEsmartHome Setup app](../../../README.md#install) keeps this folder up to date. Do not edit files here; put your own changes in a package outside `thesmarthome/`.

| Package | Contents |
|---|---|
| [core](core/) | HTTP, trusted networks for the panels, recorder, logger |
| [presence](presence/) | Everything Presence One per room (someone is there, never who) |
| [lighting](lighting/) | Scenes and evening mode per room |
| [climate](climate/) | Floor heating, ventilation |
| [energy](energy/) | Electricity price and forecast, solar, battery, grid |
| [security](security/) | Alarm (Alarmo), locks, gate, cameras, licence plate recognition |
| [outdoor](outdoor/) | Weather station, pool, garden and terrace lighting |
| [household](household/) | Robot vacuum, lawn mower |
| [media](media/) | Room speakers, Music Assistant, "Follow me" |
| [panels](panels/) | Helpers and settings for the wall panels |
| [assistant](assistant/) | Local AI, Assist pipeline, voice |

## How devices are found

The house is new, so no package names a real device. Everything is found through Home Assistant:

- **Areas (rooms).** Presence, lights, thermostats, speakers and sensors are used per area. Assign every device to its room and it is picked up.
- **Device class and domain.** For example occupancy sensors for presence, illuminance for darkness, window sensors for floor heating, covers with device class garage or gate.
- **Labels** (Settings → Labels) where the device class is not enough. The label ID must match:

| Label | On | Used by |
|---|---|---|
| `thesmarthome_manual` | Lights and thermostats that automations leave alone | lighting, climate |
| `thesmarthome_evening` | Lights that are on in the evening | lighting |
| `thesmarthome_garden` | Garden and terrace lights | outdoor |
| `thesmarthome_security` | Lights that stay on when the house is armed | security |
| `thesmarthome_wet_room` | Areas: bathrooms and laundry (humidity boosts ventilation) | climate |
| `thesmarthome_ventilation` | The ventilation fan (FTX) | climate |
| `thesmarthome_floor_heating_pump` | The floor heating circulation pump (switch), on while a room calls for heat | climate |
| `thesmarthome_grid_import` / `thesmarthome_grid_export` | The meter's import and export sensors (power and energy) | energy |
| `thesmarthome_solar` / `thesmarthome_battery` | Solar and home battery sensors | energy |
| `thesmarthome_pool` / `thesmarthome_pool_pump` / `thesmarthome_pool_heater` | Pool sensors, pump and heater | outdoor |
| `thesmarthome_notify` | Notify entities that get THEsmartHome notifications | core |

## Defaults

Helpers never use `initial`, since Home Assistant would then reset them at every restart. Each package sets its default values once, the first time it starts, and records it in `sensor.thesmarthome_defaults`. To get a package's defaults back, run `script.thesmarthome_defaults_reset` with the package name and restart.

## Dependencies between packages

`core` is needed by all of them (house mode, notifications, defaults). Lighting uses the events from `presence`. Security calls a script in `lighting`. Outdoor uses the cheap hours from `energy` if it is there, and household uses rain from `outdoor` and presence from `presence`. The assistant reads the other packages' sensors for its suggestions, and works without them.

## Rules

- Refer to secrets with `!secret`, never with real values.
- Use entity IDs that describe the function, not the house (`light.kitchen_ceiling`, not a person's name).
- No approved licence plates, codes or names in YAML. They live in Home Assistant's storage.
