# climate

Floor heating per room and ventilation.

| File | What it does |
|---|---|
| [thesmarthome_climate.yaml](thesmarthome_climate.yaml) | Every thermostat in a room follows the house mode (comfort, night setback, away, vacation) plus the room's own offset (`script.thesmarthome_climate_room_offset`). An open window turns the room's heating off. Fans with the label `thesmarthome_ventilation` run at normal, boost or away speed; humidity in rooms with the label `thesmarthome_wet_room` starts a boost (any humidity sensor there except the Everything Presence One's own). |

The label `thesmarthome_manual` keeps a thermostat out of the automations.

The valves are planned to be driven by a valve controller such as Voltlog's Tasmota ESP32 floor heating valve controller, which has no thermostat of its own. Create a Generic thermostat helper per room (valve channel as heater, the room's temperature sensor) and assign it to the room; the steps are at the top of the YAML file.
