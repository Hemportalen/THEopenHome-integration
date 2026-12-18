# outdoor

Weather station (Ecowitt), pool temperature and water quality, pump, pool heating and garden lighting.

| File | What it does |
|---|---|
| [thesmarthome_outdoor.yaml](thesmarthome_outdoor.yaml) | Outdoor temperature, rain and wind from Ecowitt. The pool pump runs its daily hours in the cheapest hours, the heater runs with it below the target, and `sensor.thesmarthome_pool_quality` checks pH, chlorine and ORP. Garden lights with the label `thesmarthome_garden` turn on at sunset. |

Pool devices are found by the labels `thesmarthome_pool`, `thesmarthome_pool_pump` and `thesmarthome_pool_heater`.
