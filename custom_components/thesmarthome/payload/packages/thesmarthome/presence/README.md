# presence

Presence per room with an Everything Presence One (EP1). It says that someone is in a room, never who. "Follow me" for music lives in [media](../media/).

| File | What it does |
|---|---|
| [thesmarthome_presence.yaml](thesmarthome_presence.yaml) | `sensor.thesmarthome_presence` (rooms with presence now and within the delay), `binary_sensor.thesmarthome_someone_home`, and the events `thesmarthome_area_occupied` and `thesmarthome_area_vacant` with the room, used by lighting. |

Name each EP1 after its room in ESPHome (for example `ep1-kitchen`) and assign it to the room's area. Only its presence is used; its light, temperature and humidity sensors are not. Any binary sensor with device class occupancy or presence in an area counts, so nothing is named in the YAML.
