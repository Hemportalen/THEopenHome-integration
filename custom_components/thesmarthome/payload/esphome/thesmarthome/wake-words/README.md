# Wake word models

`hej_huset.tflite` and `hej_huset.json` are the trained "Hej Huset" model for microWakeWord.

The THEsmartHome integration copies this folder to `/config/esphome/thesmarthome/` in Home Assistant, so the Satellite1 firmware (`hej-huset.yaml`) finds the model there. See [Wake word](../../../../../Satellite1/docs/wake-word.md).

## Version 1 (17 December 2026)

Trained on a MacBook Air with the [Wake Word Trainer for Apple Silicon](https://github.com/TaterTotterson/microWakeWord-Trainer-AppleSilicon), from the household's own recordings plus Swedish Piper voices (52 500 synthetic samples) and about 2 400 personal and cloned samples. The trainer rated it *Excellent*.

Measured on the quantized model (the one that runs on the Satellite1), on test data it was not trained on:

| | |
|---|---|
| Recall | 97.7 % (52 410 test clips) |
| False wake-ups | 0.00 per hour on almost 10 hours of speech, music, dinner parties and home sounds (target: at most 0.25) |
| Similar phrases ("hela huset", "hej hugo", "hej husse" …) | wakes on 0.4 % |
| `probability_cutoff` | 0.96 |
| `sliding_window_size` | 3 |

At a cutoff of 0.70 it missed 0.8 % in the test, still with no false wake-ups. If it feels hard to wake at home, the cutoff can be lowered in `hej-huset.yaml`.

The numbers come from synthetic and converted voices. The real test is a Satellite1 in the house.

`hej_huset.tflite` sha256: `1d25583411b65dca665111d8d13f3d66b6b1433dea129cdea0c93392751979f7`
