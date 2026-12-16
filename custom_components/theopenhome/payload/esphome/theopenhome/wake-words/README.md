# Wake word models

The trained "Hej Huset" model goes here: `hej_huset.tflite` and `hej_huset.json`.

The THEopenHome integration copies this folder to `/config/esphome/theopenhome/` in Home Assistant, so the Satellite1 firmware (`hej-huset.yaml`) finds the model there. See [Wake word](../../../../../Satellite1/docs/wake-word.md).
