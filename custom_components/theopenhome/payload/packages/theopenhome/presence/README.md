# presence

Presence per room with an Everything Presence One (EP1). It says that someone is in a room, never who. "Follow me" for music lives in [media](../media/).

| File | What it does |
|---|---|
| [theopenhome_presence.yaml](theopenhome_presence.yaml) | `sensor.theopenhome_presence` (rooms with presence now and within the delay), `binary_sensor.theopenhome_someone_home`, and the events `theopenhome_area_occupied` and `theopenhome_area_vacant` with the room, used by lighting. |

Name each EP1 after its room in ESPHome (for example `ep1-kitchen`) and assign it to the room's area. Only its presence is used; its light, temperature and humidity sensors are not. Any binary sensor with device class occupancy or presence in an area counts, so nothing is named in the YAML.
