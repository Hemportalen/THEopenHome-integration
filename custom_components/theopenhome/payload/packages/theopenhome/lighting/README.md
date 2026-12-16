# lighting

Lighting scenes, evening mode and dimming per room.

| File | What it does |
|---|---|
| [theopenhome_lighting.yaml](theopenhome_lighting.yaml) | Lights turn on when a dark room gets presence and off when it has been empty. Brightness and colour temperature follow `sensor.theopenhome_lighting_phase` (day, evening, night). Lights with the label `theopenhome_evening` are on in the evening. `script.theopenhome_lighting_scene` sets a scene in a room (auto, bright, cozy, dim, movie, night, off). |

Dark means a light sensor in the room (any sensor with device class illuminance, not the Everything Presence One's own) is below the threshold, or the sun is low if the room has none. The label `theopenhome_manual` keeps a light out of the automations.
