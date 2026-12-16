# outdoor

Weather station (Ecowitt), pool temperature and water quality, pump, pool heating and garden lighting.

| File | What it does |
|---|---|
| [theopenhome_outdoor.yaml](theopenhome_outdoor.yaml) | Outdoor temperature, rain and wind from Ecowitt. The pool pump runs its daily hours in the cheapest hours, the heater runs with it below the target, and `sensor.theopenhome_pool_quality` checks pH, chlorine and ORP. Garden lights with the label `theopenhome_garden` turn on at sunset. |

Pool devices are found by the labels `theopenhome_pool`, `theopenhome_pool_pump` and `theopenhome_pool_heater`.
