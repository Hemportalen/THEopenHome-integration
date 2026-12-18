# security

Alarm modes (Alarmo), locks, gate and garage, cameras and licence plate recognition. Approved plates and codes are stored in Home Assistant, not here.

| File | What it does |
|---|---|
| [thesmarthome_security.yaml](thesmarthome_security.yaml) | The alarm sets the house mode. Armed away: lights off, doors locked, garage and gate closed, music paused. Triggered: every light on and a notification. Doors locked at night, a notification when the garage or gate is left open, and the gate opens for approved vehicles (optional). |

Licence plates are checked by the panel integration, which fires `thesmarthome_plate_recognized` with `approved: true/false`. The plate itself never reaches this package.
