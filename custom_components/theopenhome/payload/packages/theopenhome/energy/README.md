# energy

Electricity price with forecast, power per room, solar, battery and grid.

| File | What it does |
|---|---|
| [theopenhome_energy.yaml](theopenhome_energy.yaml) | `sensor.theopenhome_electricity_price` is the full price per kWh from Nord Pool plus grid fee, energy tax, supplier fee and VAT, with a forecast until the end of tomorrow. `binary_sensor.theopenhome_electricity_cheap` is on in the cheapest hours. Grid, solar and battery power, power per room and the cost this month. |

Needs the Nord Pool integration. Meter, solar and battery sensors are found by the labels `theopenhome_grid_import`, `theopenhome_grid_export`, `theopenhome_solar` and `theopenhome_battery`. Set the fees from your own contracts.
