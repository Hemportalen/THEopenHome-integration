# THEsmartHome brain

Runs on the Mac Studio next to Ollama, so Home Assistant stays light. Home Assistant sends it the house's state changes; the brain keeps the history, counts the habits every night and keeps one suggestion ready, written by Ollama on the same Mac.

| What | Where it runs |
|---|---|
| Forwarding state changes (batched every 30 s) | Home Assistant (THEsmartHome integration) |
| History, habits, deviations, the suggestion, the answers | The brain, on the Mac |
| Writing the suggestion | Ollama, on the Mac |
| Who is speaking (voice profiles) | The brain, on the Mac |
| Checking and carrying out "Do it", creating automations | Home Assistant |

## Install

On the Mac Studio, with Ollama installed:

```bash
git clone https://github.com/Hemportalen/THEsmartHome-integration.git
cd THEsmartHome-integration/brain
./macos/install.sh            # or: ./macos/install.sh qwen3:14b
```

It installs the brain in `~/Library/Application Support/THEsmartHome`, starts it at login (launchd), and prints an address and a token. Enter them in Home Assistant: **Settings → Devices & services → THEsmartHome → Configure → Assistant**.

Logs: `~/Library/Logs/thesmarthome-brain.log`. The history is kept for four weeks.

## How a suggestion is made

1. **Habits** (every night, no AI): per room and weekday or weekend, when lights and other things are turned on and off, which hours rooms are used, when scenes are started.
2. **Deviations** (every minute): something usually off by now is on and nobody is there; a scene that is usually started about now has not been.
3. **The AI** (at most every 15 minutes, only when something changed): gets the habits, the deviations, the state of the house and the answers to earlier suggestions, and writes one suggestion or none.
4. **One at a time:** the suggestion stays until it is answered, done or two hours old. "Not now" keeps it away for a day, or a week after the third time in two weeks.
5. **Automations:** said yes to three times in three weeks at about the same time, it becomes a suggestion to do it by itself.

## Who is speaking

`/voice/*` keeps one voice profile per person: the average of their voice prints (ECAPA-TDNN from SpeechBrain, on the Mac's GPU). The install script installs it (`thesmarthome-brain[voice]`); the model is downloaded the first time a voice is learned. A match needs a similarity of 0.45 and must be 0.08 closer than the next person; from 0.6 the question is added to the profile. No audio is kept.

## Recordings of the wake word

`/wakeword/*` saves recordings of "Hej huset" (and of words that are not it) from Home Assistant as 16 kHz mono WAV files, ready for the wake word trainer:

```
~/Library/Application Support/THEsmartHome/wakeword/hej_huset/personal_samples/   the wake word
~/Library/Application Support/THEsmartHome/wakeword/hej_huset/negative_samples/   words that are not it
```

These are the only recordings the brain keeps. `DELETE /wakeword/samples` (or *Delete all recordings* in Home Assistant) removes them.

Recordings from **Lär känna** on a panel belong to a session. They wait in `hej_huset/pending/<session>/` and are moved in only when the person has done every step (`POST /session/<id>/commit`). A session that is stopped halfway is deleted (`DELETE /session/<id>`), and nothing of it is learned.

## Optimising the wake word

**Optimera väckningsordet** on a panel asks the brain to build a new version of "Hej huset" from everyone's recordings (`POST /wakeword/optimize`). The brain runs the command in `THESMARTHOME_WAKEWORD_TRAIN` and reads its progress. [scripts/train_wake_word.py](scripts/train_wake_word.py) does it with the Tater WakeWord Trainer on this Mac:

1. If `WAKEWORD_CONVERT` is set, each person's recordings are first turned into many voices (`Satellite1/tools/hej-huset/voices.py convert`).
2. The trainer gets the recordings and trains a microWakeWord model in Swedish.
3. The new version is compared with the one in use. It is taken into use only if it hears the wake word at least as well and wakes up by mistake no more often. Every version is kept in `hej_huset/models/v1, v2 ...`.

The time left on the panel comes from how long the last training on this Mac took, so it gets more exact each time. Home Assistant fetches the model (`GET /wakeword/model`) and installs it on the Satellite1s, at 03:00 or at once.

The install script sets `THESMARTHOME_WAKEWORD_TRAIN` to this script. The trainer app must be installed and open on the Mac.

## Development

```bash
pip install -e '.[test]'
pytest
```
