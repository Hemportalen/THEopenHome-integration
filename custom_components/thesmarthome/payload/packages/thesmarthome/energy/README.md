# energy

Electricity price with forecast, power per room, solar, battery and grid.

| File | What it does |
|---|---|
| [thesmarthome_energy.yaml](thesmarthome_energy.yaml) | `sensor.thesmarthome_electricity_price` is the full price per kWh from Nord Pool plus grid fee, energy tax, supplier fee and VAT, with a forecast until the end of tomorrow. `binary_sensor.thesmarthome_electricity_cheap` is on in the cheapest hours. Grid, solar and battery power, power per room and the cost this month. |

Needs the Nord Pool integration. Meter, solar and battery sensors are found by the labels `thesmarthome_grid_import`, `thesmarthome_grid_export`, `thesmarthome_solar` and `thesmarthome_battery`. Set the fees from your own contracts.
