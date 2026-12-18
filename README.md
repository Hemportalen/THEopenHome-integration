# THEopenHome for Home Assistant

A Home Assistant integration that installs and updates the [THEopenHome](https://github.com/Hemportalen) smart home configuration: YAML packages for presence, lighting, climate, energy, security, outdoor, household, media, wall panels and a local AI assistant.

> THEopenHome is under active development. Try it on a test installation first.

## What it does

- Lets you choose which modules to install, and change the choice later (**Configure**).
- Copies the chosen packages to `/config/packages/theopenhome/`, plus THEopenHome's blueprints, themes and Swedish voice commands. Your own files are never overwritten.
- Adds `packages: !include_dir_named packages` and `themes: !include_dir_merge_named themes` to `configuration.yaml` if they are missing, after making a backup. If the configuration check fails afterwards, the backup is restored.
- Adds placeholders to `secrets.yaml` for any secret the packages use that you do not have yet.
- Creates the labels the packages look for (for example `theopenhome_evening`).
- Tells you in **Settings → Repairs** when you need to restart Home Assistant or fill in `secrets.yaml`. The restart repair can restart for you.

Works on every installation type (OS, Container, Core, Supervised).

## Install with HACS

1. In HACS, open **⋮ → Custom repositories**, add `https://github.com/Hemportalen/THEopenHome-integration` with type **Integration**.
   Or use the button: [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Hemportalen&repository=THEopenHome-integration&category=integration)
2. Download **THEopenHome** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → THEopenHome** and choose your modules. This adds the row for the house; **Reconfigure** on it changes the modules later. Every THEopenHome device (THEwallSwitch, Satellite1, Everything Presence Pro, weather station) gets a row of its own below it.
4. Follow the repairs: fill in `secrets.yaml` if asked, and restart.

Updates show up in HACS. After an update, restart once to get the new integration, and once more when the repair asks you to, to load the updated packages.

## Modules

| Module | Contents |
|---|---|
| core (always) | House mode, notifications, recorder and logger settings, defaults |
| presence | Everything Presence One per room |
| lighting | Scenes and evening mode per room (uses presence) |
| climate | Floor heating, ventilation |
| energy | Electricity price (Nord Pool), solar, battery, grid |
| security | Alarm (Alarmo), locks, gate, cameras |
| outdoor | Weather station, pool, garden lights |
| household | Robot vacuum, lawn mower (uses outdoor and presence) |
| media | Room speakers, Music Assistant, "Follow me" |
| panels | Helpers and settings for the wall panels |
| assistant | Local AI, Assist pipeline, voice |

Devices are found through areas, device classes and labels, so no package names a real device. Each module's README in `/config/packages/theopenhome/<module>/` explains what it needs.

## Companion integrations

With **Install companion integrations** on (the default, in the module list),
THEopenHome adds what it builds on, once each, in the background:

| What | How |
|---|---|
| Meteorologisk institutt (Met.no) | Added for the home's position, as Home Assistant's own onboarding does. |
| ESPHome Device Builder | On Home Assistant OS: the app is installed and started. |
| Music Assistant | On Home Assistant OS: the app is installed and started (its store repository is added if needed) and the integration it announces is added without asking. |

A notification says what was added. Something you remove afterwards is not put
back. Without the Supervisor (Home Assistant Container or Core) apps cannot be
installed; a repair says which to install yourself. Weather station
integrations (Ecowitt, Tempest and others) are still added by you, see below.

## THEwallSwitch

THEopenHome's [THEwallSwitch](https://github.com/Hemportalen/THEopenHome/tree/main/THEwallSwitch) is an ESP32 controller with Ethernet (PoE) that reads up to 8 THEsmartKnob and THEtoggleSwitches modules. The integration decides what they do:

1. Connect the controller to the network. **Settings → Devices & services** shows one card, **THEwallSwitch found**, for every controller found (not one card each).
2. Open the card, choose the controllers to add, then the room and name of each. They are added to ESPHome at the same time.
3. Each controller gets its own row under **THEopenHome**. Its **Configure** lists every module it has found by I2C address; choose a name, a room and a category for each module, then what it controls. **Reconfigure** changes the controller's name and room.

Controllers already added in ESPHome can be added with **Add entry** on the THEopenHome page. Settings made in version 0.2 (under THEopenHome → Configure) move to the controller's own row by themselves.

| THEsmartKnob | Turn | Press |
|---|---|---|
| Volume | volume | play/pause |
| Lighting | brightness | on/off |
| Curtains | position | open/close |
| Temperature | set point | |
| Colour temperature | warmer/cooler | on/off |
| Fan speed | speed | on/off |
| Own automation | events only | events only |

Turning while the knob is held down can control a second entity, with its own category.

| THEtoggleSwitches (per toggle) | L1 | L2 |
|---|---|---|
| On/Off | on | off |
| Lighting | on, with brightness and colour temperature | off |
| Curtains/blinds | open | close |
| Scene | scene A | scene B |
| Fan/ventilation | boost speed | normal speed |
| Garage door/gate | open | close |
| House mode | option A | option B |
| Media | play | pause |
| Own automation | events only | events only |

On/Off and Lighting can also switch on every flip, wherever the toggle points.

- The settings belong to the I2C address, so a replacement module with the same DIP setting works straight away.
- Each module becomes its own device in the room you choose. Entities that do not fit the module are hidden.
- **Settings → Repairs** tells you about a module that is not set up yet, a module that has gone missing and a toggle with a wiring fault.
- Locks and the alarm are deliberately not categories: a switch on the wall should not unlock the door.

## Weather station

The weather station gives the house its outdoor temperature, humidity, wind, gust, rain, solar radiation and UV, measured at home instead of the forecast. Any brand that Home Assistant supports works: Ecowitt and Fine Offset (Froggit, Sainlogic, Bresser WiFi …), Netatmo, WeatherFlow Tempest, Davis (WeatherLink), Ambient Weather, and others.

1. Add the station's own integration first (for example Ecowitt).
2. **Settings → Devices & services → THEopenHome → Add device → Weather station**, choose the brand and the station (for Netatmo: the outdoor, wind and rain modules), and give it a name. If the brand's integration is missing, the flow links to it with instructions. The same can be done on a wall panel under **Admin › Enheter › Väderstation**.

THEopenHome finds the sensors by their device class and labels them (`theopenhome_station_temperature`, `…_wind`, `…_rain_today` …); the wall panels read those labels. A sensor can also be given a label by hand. Removing the station removes the labels.

## Satellite1

The [Satellite1](https://futureproofhomes.net) from FutureProofHomes is the voice assistant's ears in each room. ESPHome talks to it; THEopenHome gives it a row and its settings:

1. Connect the Satellite1 to the network. **Settings → Devices & services** shows one card, **Satellite1 found**, for every Satellite1 found.
2. Open the card, choose the ones to add, then the room and name of each.
3. **Configure** on its row: wake word, wake word sensitivity, assistant and the sound when the wake word is heard. They are read from and set on the device. **Reconfigure** changes the name and room.

Firmware updates show up under **Settings → Updates**, from the Satellite1's own firmware.

### Roles per room

Each Satellite1 can have a role, so the assistant knows who it is talking to. **Configure → Role** on its row:

- **Who is usually here** (a name), **a child** and **age**.
- **Roles:** *Child* (simple language, child-friendly), *Homework help* (never the answer straight away, only hints and questions), *Bedtime* (calm and short).
- **Own instructions**, for example "Only help Lisa with her studies".
- **May control the house:** off means nothing in the house can be controlled from this Satellite1.

It applies straight away. To use it:

1. **THEopenHome → Configure → Assistant:** choose the house AI agent (for example an Ollama conversation agent with the AI tool *Device control*), and an agent without AI tools for Satellite1s that may not control the house.
2. **Settings → Voice assistants:** choose **THEopenHome** as the conversation agent of the assistant the Satellite1s use. THEopenHome turns *Prefer handling commands locally* off by itself, since it answers simple commands itself.

THEopenHome passes each question on to the chosen agent, with the room's role added to that agent's own instructions. The roles are instructions to the AI, not a lock: a local model mostly follows them, but not always. Turning off home control is a real limit.

### Answers in the ceiling speakers

The Satellite1 listens; the room's ceiling speakers answer. **Configure → Answers** on its row:

- **The room's ceiling speakers** (default): a Music Assistant speaker in the same room, otherwise another speaker there. The Satellite1's own speaker is never chosen.
- **A speaker I choose.**
- **The Satellite1's own speaker.**

THEopenHome's assistant reads the answer with the voice of the Satellite1's assistant (Piper) and plays it as an announcement: music is lowered and comes back afterwards. The Satellite1 gets an empty answer, so it stays quiet. When the AI asks something back (homework help does), the Satellite1 waits until the speakers are done before it listens again. A command that only changes things in the same room ("turn on the light") gets no spoken answer; you see it happen. If no speaker is found, the Satellite1 answers itself.

This needs **THEopenHome** as the conversation agent, with *Prefer handling commands locally* off.

**Timers** ring in the same speakers with THEopenHome's Satellite1 firmware (`theopenhome/timers.yaml`). THEopenHome says *"Timern pasta är klar"* every few seconds until it is stopped. Say "Stop" or press the Satellite1's button, as before. Without a speaker in the room, or without Home Assistant, the Satellite1 rings itself. THEopenHome puts the firmware parts in `/config/esphome/theopenhome/`, where the ESPHome Device Builder finds them. The trained "Hej huset" model goes there too.

## Wall panels (THEhomePanel) and THEtv

The wall panels and the TVs with THEtv are THEopenHome devices, each with its own row under **Settings → Devices & services → THEopenHome** (the code is in `custom_components/theopenhome/panels/`).

- **Found on the network, one card per kind.** Panels (a Raspberry Pi with *panel* in its hostname) found at the same time share one card, **Wall panels (3)**, and are installed one after the other with one login over SSH; the password is never stored. TVs with THEtv share one card too and are added one at a time, each with the code it shows. **Add device → Wall panel / THEtv** adds one by its address.
- **A TV without THEtv** (an Android TV or Google TV with its own home screen) gets the card **TV without THEtv**: it installs THEtv from Home Assistant and then, on the same card, asks for the code the TV shows, its room and which IR transmitter learns its power button.
- **On a panel**, every device found (a panel, a TV, a Satellite1, a THEwallSwitch, an Everything Presence Pro) is added after the house code, also when Admin is unlocked. Home Assistant checks the code.
- **Each panel** has brightness, screen on/off, orientation, room, Bluetooth proxy, restart, shutdown, reload, online, CPU temperature, IP address, last boot and agent updates. **Reconfigure** installs a re-flashed panel again and keeps its settings. **Each TV** has power on and off, whether the screen is on, and *Restore the TV*; **Reconfigure** pairs its power button again.
- The panel UI is served at `/theopenhome-panel/`, the agent files at `/theopenhome-panel/agent/` (checked against SHA-256 sums). The settings (house, panels, people, number plates, the house code as a salted hash) are in `.storage/theopenhome_panels`.
- **New house code** (`theopenhome.new_house_code`, in Developer tools › Actions) gives a one-time code when the house code is forgotten.

**Moving from THEhomeDisplay.** Up to version 0.12 the panels and TVs were a separate integration, THEhomeDisplay, that THEopenHome copied into `custom_components`. With 0.13 THEopenHome removes it and asks for one restart; after it, every panel and TV is listed under THEopenHome with the same devices, entity IDs, rooms, names, settings, house code and Admin PIN, and the TVs keep their login and power button. The panels need no new install.

## Everything Presence Pro

The [Everything Presence Pro](https://docs.everythingsmart.io/s/products/doc/everything-presence-pro-nh3fIXmow9) from Everything Smart Technology sees who is in a room and where. ESPHome talks to it; THEopenHome gives it a row, and the wall panels set it up by touch:

1. Connect the sensor to the network. Every wall panel asks to add it (house code, room, a name you write), and **Settings → Devices & services** shows a card, **Everything Presence Pro found**, too.
2. Right after it is added, and later under **Admin › Enheter › Everything Presence Pro** on a panel: draw the room around the sensor, up to four zones and two areas to ignore (dragged with a finger), how long the room and each zone stay occupied, the sensor's angle and range, the static presence sensor's range and sensitivity (its *Apply* buttons are pressed for you), the LED and the relay. The people it sees right now are shown as dots in the drawing.
3. With the CO2 module, the panel shows the CO2 level and can calibrate it.

The zones are the firmware's polygon zones (`Polygon Zone 1–4`, `Polygon Exclusion 1–2`); drawing zone 2–4 turns on their entities. The room drawing is kept by THEopenHome. The sensor's temperature and humidity are not used.

## Suggestions from the house AI

The panels' Home page shows one suggestion at a time, written by Ollama from the house's habits: "Nobody is in the kitchen and the light is on. Turn it off?" with **Do it** and **Not now**. Nothing happens without a yes.

The work is done on the Mac Studio, next to Ollama, by THEopenHome's **brain** ([brain/](brain/README.md)). Home Assistant only sends it the state changes (every 30 seconds) and asks for the suggestion.

1. Install the brain on the Mac: `brain/macos/install.sh`. It prints an address and a token.
2. **THEopenHome → Configure → Assistant:** enter them. Choose quiet hours (no new suggestions at night) and whether new suggestions are also said in rooms where someone is.

- **Habits:** counted every night from the last four weeks, per room and weekday or weekend. The first time, Home Assistant sends the brain its history once, a day at a time.
- **One at a time:** a suggestion stays until it is answered, done, or two hours old. *Not now* keeps it away for a day (a week after the third time).
- **Automations:** said yes to three times at about the same time, it comes back as "Shall I turn off the kitchen light at 22:50 every weekday?". *Yes* adds the automation to `automations.yaml`.
- **Safe actions only:** Home Assistant checks every action again: only entities exposed to the assistant, and never unlocking, disarming or opening.
- `sensor.theopenhome_assistant_suggestion` holds the suggestion; the buttons and the action `theopenhome.suggestion_answer` answer it.

## New owner

When the house is sold, the seller hands it over on a wall panel (**Admin › Ny ägare**): a backup is made, people, phones, voices, cars and what the house has learned are removed, and the buyer gets a one-time house code and a guided **Välkommen hem**. THEopenHome's part is the service `theopenhome.new_owner` (administrators only), also under the house's **Configure › New owner**: it forgets every voice and role and the brain's history, habits and suggestions, and the brain learns only from the handover on. See [Owner change](https://github.com/Hemportalen/THEopenHome/blob/main/Home%20Assistant/docs/owner-change.md) in the main repository.

## Who is speaking

Each person in the house gets a voice profile, so the assistant knows who is asking and uses that person's own role in every room. It runs on the Mac Studio too (an ECAPA-TDNN model in the brain); no recordings are kept, only voice prints.

1. **THEopenHome → Configure → Assistant → Recognise who is speaking** (on by default once the brain is set up). THEopenHome sets up the voice assistants by itself: they get THEopenHome's speech-to-text, which passes the audio on to the one they had (Whisper) for the words. Turned off, each gets its own back.
2. **Settings → Repairs** shows *Learn Lisa's voice* for every person without a profile. Lisa stands by a Satellite1 and reads 15 phrases aloud when it asks for them (about 3 minutes).
3. **Configure → People:** each person's role (child, age, homework help, bedtime, own instructions, may control the house). When the voice is not recognised, the Satellite1's role is used.

- **Better with time:** a question recognised with confidence is added to the profile, the newest weighing most.
- **"It wasn't Lisa, it was Erik"** (*"Det var inte Lisa, det var Erik"*) moves the last question to Erik.
- **New owner:** **Configure → New owner** forgets every voice and every person's role.
- Recognising a voice is not a login: it chooses the role, and never unlocks anything. Short commands are harder; it works best from about two seconds of speech.

## Recording the wake word "Hej huset"

THEopenHome's own wake word is trained on the Mac Studio, and it gets much better with the household's own voices. **Configure → Wake word** records them on a Satellite1, through the same microphones that will listen for it:

1. Choose who is speaking and which Satellite1. It asks for *Hej huset* about 20 times (normally, quietly, quickly, a few steps away), then for eight words that are not it (*hej*, *huset*, *hela huset* ...). About three minutes per person.
2. The audio goes to the brain, which saves it as WAV files on the Mac Studio, in the folders the wake word trainer reads. Home Assistant keeps none of it.
3. When the training is done, **Configure → Wake word → Delete all recordings** removes them from the Mac.

It needs the brain and *Recognise who is speaking* (the audio comes through THEopenHome's speech-to-text). How the model is trained and put on the Satellite1: [Wake word](https://github.com/Hemportalen/THEopenHome/blob/main/Satellite1/docs/wake-word.md).

## Getting to know a person on a panel

On a wall panel, **Admin › Personer › Lär känna Lisa** does it all at once. The Satellite1 in the panel's room listens while the panel shows one step at a time: 15 everyday sentences (for *who is speaking*), then *Hej huset* in different tones, close and 4–5 metres away. The panel drives it through the action `theopenhome.get_to_know`. Nothing is saved unless every step is done; **Avsluta** forgets all of it.

**Optimera väckningsordet** (`theopenhome.optimize_wake_word`) then builds a new version of *Hej huset* from everyone's recordings on the Mac Studio. `sensor.theopenhome_wake_word` shows how far it has come and how long is left. A better version is put in `esphome/theopenhome/wake-words/` and installed on every Satellite1 at 03:00, or at once if that was chosen (each one restarts, one at a time).

## Things to know

- The core package sets `http`, `recorder` and `logger`. If your `configuration.yaml` already sets the same options, Home Assistant reports a conflict; the repair shows the error.
- The wall panels log in from their own network with trusted networks. Home Assistant only reads that from `configuration.yaml`, so the integration does not change it. See the comments at the top of the core package.
- Removing the integration leaves the installed files in place so the house keeps working. Delete `/config/packages/theopenhome/` to remove them.
- Do not edit files under `packages/theopenhome/`; they are replaced on update. Put your own changes in a package next to it.

## Without HACS

Copy `custom_components/theopenhome` into `/config/custom_components/` and restart. On Home Assistant OS you can also use the THEopenHome Setup app from [THEopenHome-apps](https://github.com/Hemportalen/THEopenHome-apps).

## Development

The files in `custom_components/theopenhome/payload/` come from the main THEopenHome repository. Update them with `scripts/sync-payload.sh /path/to/THEopenHome` (it also builds the wall panel UI and copies it, the panel installer and agent, and `Nova.apk` from the newest THEtv release, fetched with `gh`, or from `NOVA_APK=/path/to/Nova.apk`, into `custom_components/theopenhome/panels/`; Node.js is needed), then run the tests:

```bash
pip install -r requirements_test.txt
pytest
```

## License

MIT
