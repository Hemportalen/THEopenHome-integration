# lighting

Lighting scenes, evening mode and dimming per room.

| File | What it does |
|---|---|
| [thesmarthome_lighting.yaml](thesmarthome_lighting.yaml) | Lights turn on when a dark room gets presence and off when it has been empty. Brightness and colour temperature follow `sensor.thesmarthome_lighting_phase` (day, evening, night). Lights with the label `thesmarthome_evening` are on in the evening. `script.thesmarthome_lighting_scene` sets a scene in a room (auto, bright, cozy, dim, movie, night, off). |

Dark means a light sensor in the room (any sensor with device class illuminance, not the Everything Presence One's own) is below the threshold, or the sun is low if the room has none. The label `thesmarthome_manual` keeps a light out of the automations.
