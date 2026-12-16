# THEopenHome brain

Runs on the Mac Studio next to Ollama, so Home Assistant stays light. Home Assistant sends it the house's state changes; the brain keeps the history, counts the habits every night and keeps one suggestion ready, written by Ollama on the same Mac.

| What | Where it runs |
|---|---|
| Forwarding state changes (batched every 30 s) | Home Assistant (THEopenHome integration) |
| History, habits, deviations, the suggestion, the answers | The brain, on the Mac |
| Writing the suggestion | Ollama, on the Mac |
| Who is speaking (voice profiles) | The brain, on the Mac |
| Checking and carrying out "Do it", creating automations | Home Assistant |

## Install

On the Mac Studio, with Ollama installed:

```bash
git clone https://github.com/Hemportalen/THEopenHome-integration.git
cd THEopenHome-integration/brain
./macos/install.sh            # or: ./macos/install.sh qwen3:14b
```

It installs the brain in `~/Library/Application Support/THEopenHome`, starts it at login (launchd), and prints an address and a token. Enter them in Home Assistant: **Settings → Devices & services → THEopenHome → Configure → Assistant**.

Logs: `~/Library/Logs/theopenhome-brain.log`. The history is kept for four weeks.

## How a suggestion is made

1. **Habits** (every night, no AI): per room and weekday or weekend, when lights and other things are turned on and off, which hours rooms are used, when scenes are started.
2. **Deviations** (every minute): something usually off by now is on and nobody is there; a scene that is usually started about now has not been.
3. **The AI** (at most every 15 minutes, only when something changed): gets the habits, the deviations, the state of the house and the answers to earlier suggestions, and writes one suggestion or none.
4. **One at a time:** the suggestion stays until it is answered, done or two hours old. "Not now" keeps it away for a day, or a week after the third time in two weeks.
5. **Automations:** said yes to three times in three weeks at about the same time, it becomes a suggestion to do it by itself.

## Who is speaking

`/voice/*` keeps one voice profile per person: the average of their voice prints (ECAPA-TDNN from SpeechBrain, on the Mac's GPU). The install script installs it (`theopenhome-brain[voice]`); the model is downloaded the first time a voice is learned. A match needs a similarity of 0.45 and must be 0.08 closer than the next person; from 0.6 the question is added to the profile. No audio is kept.

## Recordings of the wake word

`/wakeword/*` saves recordings of "Hej huset" (and of words that are not it) from Home Assistant as 16 kHz mono WAV files, ready for the wake word trainer:

```
~/Library/Application Support/THEopenHome/wakeword/hej_huset/personal_samples/   the wake word
~/Library/Application Support/THEopenHome/wakeword/hej_huset/negative_samples/   words that are not it
```

These are the only recordings the brain keeps. `DELETE /wakeword/samples` (or *Delete all recordings* in Home Assistant) removes them.

## Development

```bash
pip install -e '.[test]'
pytest
```
