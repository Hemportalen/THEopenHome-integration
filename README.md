# THEsmartHome for Home Assistant

A Home Assistant integration that installs and updates the [THEsmartHome](https://github.com/Hemportalen) smart home configuration: YAML packages for presence, lighting, climate, energy, security, outdoor, household, media, wall panels and a local AI assistant.

> THEsmartHome is under active development. Try it on a test installation first.

## What it does

- Lets you choose which modules to install, and change the choice later (**Configure**).
- Copies the chosen packages to `/config/packages/thesmarthome/`, plus THEsmartHome's blueprints, themes and Swedish voice commands. Your own files are never overwritten.
- Adds `packages: !include_dir_named packages` and `themes: !include_dir_merge_named themes` to `configuration.yaml` if they are missing, after making a backup. If the configuration check fails afterwards, the backup is restored.
- Adds placeholders to `secrets.yaml` for any secret the packages use that you do not have yet.
- Creates the labels the packages look for (for example `thesmarthome_evening`).
- Tells you in **Settings → Repairs** when you need to restart Home Assistant or fill in `secrets.yaml`. The restart repair can restart for you.

Works on every installation type (OS, Container, Core, Supervised).

## Install with HACS

1. In HACS, open **⋮ → Custom repositories**, add `https://github.com/Hemportalen/THEsmartHome-integration` with type **Integration**.
   Or use the button: [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Hemportalen&repository=THEsmartHome-integration&category=integration)
2. Download **THEsmartHome** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → THEsmartHome** and choose your modules. This adds the row for the house; **Reconfigure** on it changes the modules later. Every THEsmartHome device (THEwallSwitch, Satellite1, Everything Presence Pro, weather station) gets a row of its own below it.
4. Follow the repairs: fill in `secrets.yaml` if asked, and restart.

Updates show up in HACS. After an update, restart once to get the new integration, and once more when the repair asks you to, to load the updated packages.

## Moving from THEopenHome

Up to version 0.13 this integration was called THEopenHome (domain `theopenhome`). A house that runs it moves over like this:

1. In HACS, remove **THEopenHome** (only the download; do not delete the integration under Settings), add `https://github.com/Hemportalen/THEsmartHome-integration` as a custom repository, download **THEsmartHome** and restart Home Assistant.
2. **Settings → Devices & services → Add integration → THEsmartHome** says that THEopenHome is set up and offers to move it. Everything moves in one go: modules and settings, every device row (THEwallSwitch, Satellite1, Everything Presence Pro, weather station, wall panels, TVs), devices and entities with their names, rooms and history, labels and the voice assistant. Entity IDs, unique IDs and labels with `theopenhome` get `thesmarthome`, the packages' own helpers and automations included, so their history follows. Your own `automations.yaml`, `scripts.yaml`, `scenes.yaml`, `configuration.yaml`, `secrets.yaml`, dashboards and ESPHome device files are rewritten to the new names after a backup (`*.theopenhome-backup`).
3. Restart when the repair asks for it. THEsmartHome's packages are loaded under their new names.
4. **Wall panels:** each panel shows an agent update (0.4.0). The update moves the panel to the new names by itself (folders, services, the Thread border router's data); until then it keeps working with the old ones.
5. **THEwallSwitch** controllers with firmware from THEopenHome's time are still recognised; new firmware reports THEsmartHome.
6. **THEtv:** the app was called Nova and is now THEtv, with a new app ID (`se.thesmarthome.thetv`). TVs with Nova keep working. Installing THEtv on a TV (from its card or with the installer) removes Nova; the TV then gets a new row, and the old one can be deleted.
7. **The brain:** it is now [THEaiBrain](https://github.com/Hemportalen/THEsmartHome/tree/main/THEaiBrain) in the main repository. Run its installer on the Mac; it stops the old brain and moves its history, recordings and token, so nothing changes in Home Assistant.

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

Devices are found through areas, device classes and labels, so no package names a real device. Each module's README in `/config/packages/thesmarthome/<module>/` explains what it needs.

## Companion integrations

With **Install companion integrations** on (the default, in the module list),
THEsmartHome adds what it builds on, once each, in the background:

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

THEsmartHome's [THEwallSwitch](https://github.com/Hemportalen/THEsmartHome/tree/main/THEwallSwitch) is an ESP32 controller with Ethernet (PoE) that reads up to 8 THEsmartKnob and THEtoggleSwitches modules. The integration decides what they do:

1. Connect the controller to the network. **Settings → Devices & services** shows one card, **THEwallSwitch found**, for every controller found (not one card each).
2. Open the card, choose the controllers to add, then the room and name of each. They are added to ESPHome at the same time.
3. Each controller gets its own row under **THEsmartHome**. Its **Configure** lists every module it has found by I2C address; choose a name, a room and a category for each module, then what it controls. **Reconfigure** changes the controller's name and room.

Controllers already added in ESPHome can be added with **Add entry** on the THEsmartHome page. Settings made in version 0.2 (under THEsmartHome → Configure) move to the controller's own row by themselves.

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
2. **Settings → Devices & services → THEsmartHome → Add device → Weather station**, choose the brand and the station (for Netatmo: the outdoor, wind and rain modules), and give it a name. If the brand's integration is missing, the flow links to it with instructions. The same can be done on a wall panel under **Admin › Enheter › Väderstation**.

THEsmartHome finds the sensors by their device class and labels them (`thesmarthome_station_temperature`, `…_wind`, `…_rain_today` …); the wall panels read those labels. A sensor can also be given a label by hand. Removing the station removes the labels.

## Satellite1

The [Satellite1](https://futureproofhomes.net) from FutureProofHomes is the voice assistant's ears in each room. ESPHome talks to it; THEsmartHome gives it a row and its settings:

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

1. **THEsmartHome → Configure → Assistant:** choose the **assistant that controls the home** (for example an Ollama or ChatGPT conversation agent with the AI tool *Device control*) and a **conversation assistant** without AI tools, used by Satellite1s that may not control the house.
2. **Settings → Voice assistants:** choose **THEsmartHome** as the conversation agent of the assistant the Satellite1s use. THEsmartHome turns *Prefer handling commands locally* off by itself, since it answers simple commands itself.

THEsmartHome passes each question on to the chosen agent, with the room's role added to that agent's own instructions. The roles are instructions to the AI, not a lock: a local model mostly follows them, but not always. Turning off home control is a real limit.

### Answers in the ceiling speakers

The Satellite1 listens; the room's ceiling speakers answer. **Configure → Answers** on its row:

- **The room's ceiling speakers** (default): a Music Assistant speaker in the same room, otherwise another speaker there. The Satellite1's own speaker is never chosen.
- **A speaker I choose.**
- **The Satellite1's own speaker.**

THEsmartHome's assistant reads the answer with the voice of the Satellite1's assistant (Piper) and plays it as an announcement: music is lowered and comes back afterwards. The Satellite1 gets an empty answer, so it stays quiet. When the AI asks something back (homework help does), the Satellite1 waits until the speakers are done before it listens again. A command that only changes things in the same room ("turn on the light") gets no spoken answer; you see it happen. If no speaker is found, the Satellite1 answers itself.

This needs **THEsmartHome** as the conversation agent, with *Prefer handling commands locally* off.

**Timers** ring in the same speakers with THEsmartHome's Satellite1 firmware (`thesmarthome/timers.yaml`). THEsmartHome says *"Timern pasta är klar"* every few seconds until it is stopped. Say "Stop" or press the Satellite1's button, as before. Without a speaker in the room, or without Home Assistant, the Satellite1 rings itself. THEsmartHome puts the firmware parts in `/config/esphome/thesmarthome/`, where the ESPHome Device Builder finds them. The trained "Hej huset" model goes there too.

## Wall panels (THEhomePanel) and THEtv

The wall panels and the TVs with THEtv are THEsmartHome devices, each with its own row under **Settings → Devices & services → THEsmartHome** (the code is in `custom_components/thesmarthome/panels/`).

- **Found on the network, one card per kind.** Panels (a Raspberry Pi with *panel* in its hostname) found at the same time share one card, **Wall panels (3)**, and are installed one after the other with one login over SSH; the password is never stored. TVs with THEtv share one card too and are added one at a time, each with the code it shows. **Add device → Wall panel / THEtv** adds one by its address.
- **A TV without THEtv** (an Android TV or Google TV with its own home screen) gets the card **TV without THEtv**: it installs THEtv from Home Assistant and then, on the same card, asks for the code the TV shows, its room and which IR transmitter learns its power button.
- **On a panel**, every device found (a panel, a TV, a Satellite1, a THEwallSwitch, an Everything Presence Pro) is added after the house code, also when Admin is unlocked. Home Assistant checks the code.
- **Each panel** has brightness, screen on/off, orientation, room, Bluetooth proxy, restart, shutdown, reload, online, CPU temperature, IP address, last boot and agent updates. **Reconfigure** installs a re-flashed panel again and keeps its settings. **Each TV** has power on and off, whether the screen is on, and *Restore the TV*; **Reconfigure** pairs its power button again.
- **The Bluetooth proxy** on each panel (btproxy, an ESPHome device named `<panel>-bluetooth`) is added to Home Assistant by THEsmartHome itself, encrypted with a key the panel makes when it is installed and its agent reports. Panels from before agent 0.5.0 get their key when the agent updates.
- The panel UI is served at `/thesmarthome-panel/`, the agent files at `/thesmarthome-panel/agent/` (checked against SHA-256 sums). The settings (house, panels, people, number plates, the house code as a salted hash) are in `.storage/thesmarthome_panels`.
- **The admin panel** for a computer, such as the Mac Studio in the technical room: `/thesmarthome-panel/?admin` in a browser (log in to Home Assistant). Everything under Admin on the panels with a menu on the left, opened with the house code, plus **AI och nycklar**: the OpenAI key is checked with OpenAI and kept in Home Assistant's OpenAI integration (ChatGPT), and ChatGPT can be chosen to write the suggestions. The panels only ever see the key's last four characters.
- **New house code** (`thesmarthome.new_house_code`, in Developer tools › Actions) gives a one-time code when the house code is forgotten.

**Moving from THEhomeDisplay.** Up to version 0.12 the panels and TVs were a separate integration, THEhomeDisplay, that THEsmartHome copied into `custom_components`. With 0.13 THEsmartHome removes it and asks for one restart; after it, every panel and TV is listed under THEsmartHome with the same devices, entity IDs, rooms, names, settings, house code and Admin PIN, and the TVs keep their login and power button. The panels need no new install.

## Everything Presence Pro

The [Everything Presence Pro](https://docs.everythingsmart.io/s/products/doc/everything-presence-pro-nh3fIXmow9) from Everything Smart Technology sees who is in a room and where. ESPHome talks to it; THEsmartHome gives it a row, and the wall panels set it up by touch:

1. Connect the sensor to the network. Every wall panel asks to add it (house code, room, a name you write), and **Settings → Devices & services** shows a card, **Everything Presence Pro found**, too.
2. Right after it is added, and later under **Admin › Enheter › Everything Presence Pro** on a panel: draw the room around the sensor, up to four zones and two areas to ignore (dragged with a finger), how long the room and each zone stay occupied, the sensor's angle and range, the static presence sensor's range and sensitivity (its *Apply* buttons are pressed for you), the LED and the relay. The people it sees right now are shown as dots in the drawing.
3. With the CO2 module, the panel shows the CO2 level and can calibrate it.

The zones are the firmware's polygon zones (`Polygon Zone 1–4`, `Polygon Exclusion 1–2`); drawing zone 2–4 turns on their entities. The room drawing is kept by THEsmartHome. The sensor's temperature and humidity are not used.

## Suggestions from the house AI

The panels' Home page shows one suggestion at a time, written by an AI from the house's habits: "Nobody is in the kitchen and the light is on. Turn it off?" with **Do it** and **Not now**. Nothing happens without a yes.

The work is done by [THEaiBrain](https://github.com/Hemportalen/THEsmartHome/tree/main/THEaiBrain), THEsmartHome's AI brain. Home Assistant only sends it the state changes (every 30 seconds) and asks for the suggestion. It runs in one of two ways:

- **On a computer of your own** (Mac or Windows) next to Ollama: [install THEaiBrain](https://github.com/Hemportalen/THEsmartHome/tree/main/THEaiBrain#install) there. It announces itself on the local network, and THEsmartHome asks you to accept it under **Settings → Devices & services**; then it fetches the token and sets everything up. If the computer gets a new address, THEsmartHome follows it. The installer also prints the address and token, to enter them by hand under **THEsmartHome → Configure → Assistant**.
- **Without a computer for AI**, as the **THEaiBrain** app in Home Assistant (Home Assistant OS): the brain runs in the app and the cloud AI you have chosen as Home Assistant's AI task (such as ChatGPT) writes the suggestions, so the heavy work is done in the cloud. Install the app from [THEsmartHome apps](https://github.com/Hemportalen/THEsmartHome-apps); THEsmartHome finds it by itself and asks you to accept it under **Settings → Devices & services**.

Under **THEsmartHome → Configure → Assistant**, choose quiet hours (no new suggestions at night), whether new suggestions are also said in rooms where someone is, and **who writes the suggestions**:

- **THEaiBrain** (default): the brain writes them with its own AI (Ollama on the computer, or Home Assistant's AI task in the app).
- **Home Assistant's AI task**: the brain still decides when there is something to suggest and checks what may be suggested, but the AI task you choose (for example ChatGPT) writes the text. Use this to keep a computer of your own but let a cloud agent do the writing.

Whichever you choose, the voices, voice profiles and the wake word stay in THEaiBrain and keep working the same way.

- **Habits:** counted every night from the last four weeks, per room and weekday or weekend. The first time, Home Assistant sends the brain its history once, a day at a time.
- **One at a time:** a suggestion stays until it is answered, done, or two hours old. *Not now* keeps it away for a day (a week after the third time).
- **Automations:** said yes to three times at about the same time, it comes back as "Shall I turn off the kitchen light at 22:50 every weekday?". *Yes* adds the automation to `automations.yaml`.
- **Safe actions only:** Home Assistant checks every action again: only entities exposed to the assistant, and never unlocking, disarming or opening.
- `sensor.thesmarthome_assistant_suggestion` holds the suggestion; the buttons and the action `thesmarthome.suggestion_answer` answer it.

## New owner

When the house is sold, the seller hands it over on a wall panel (**Admin › Ny ägare**): a backup is made, people, phones, voices, cars and what the house has learned are removed, and the buyer gets a one-time house code and a guided **Välkommen hem**. THEsmartHome's part is the service `thesmarthome.new_owner` (administrators only), also under the house's **Configure › New owner**: it forgets every voice and role and the brain's history, habits and suggestions, and the brain learns only from the handover on. See [Owner change](https://github.com/Hemportalen/THEsmartHome/blob/main/Home%20Assistant/docs/owner-change.md) in the main repository.

## Who is speaking

Each person in the house gets a voice profile, so the assistant knows who is asking and uses that person's own role in every room. It runs on the Mac Studio too (an ECAPA-TDNN model in the brain); no recordings are kept, only voice prints.

1. **THEsmartHome → Configure → Assistant → Recognise who is speaking** (on by default once the brain is set up). THEsmartHome sets up the voice assistants by itself: they get THEsmartHome's speech-to-text, which passes the audio on to the one they had (Whisper) for the words. Turned off, each gets its own back.
2. **Settings → Repairs** shows *Learn Lisa's voice* for every person without a profile. Lisa stands by a Satellite1 and reads 15 phrases aloud when it asks for them (about 3 minutes).
3. **Configure → People:** each person's role (child, age, homework help, bedtime, own instructions, may control the house). When the voice is not recognised, the Satellite1's role is used.

- **Better with time:** a question recognised with confidence is added to the profile, the newest weighing most.
- **"It wasn't Lisa, it was Erik"** (*"Det var inte Lisa, det var Erik"*) moves the last question to Erik.
- **New owner:** **Configure → New owner** forgets every voice and every person's role.
- Recognising a voice is not a login: it chooses the role, and never unlocks anything. Short commands are harder; it works best from about two seconds of speech.

## Recording the wake word "Hej huset"

THEsmartHome's own wake word is trained by THEaiBrain, and it gets much better with the household's own voices. **Configure → Wake word** records them on a Satellite1, through the same microphones that will listen for it:

1. Choose who is speaking and which Satellite1. It asks for *Hej huset* about 20 times (normally, quietly, quickly, a few steps away), then for eight words that are not it (*hej*, *huset*, *hela huset* ...). About three minutes per person.
2. The audio goes to THEaiBrain, which saves it as WAV files in the folders the wake word trainer reads. Home Assistant keeps none of it.
3. When the training is done, **Configure → Wake word → Delete all recordings** removes them from the Mac.

It needs the brain and *Recognise who is speaking* (the audio comes through THEsmartHome's speech-to-text). How the model is trained and put on the Satellite1: [Wake word](https://github.com/Hemportalen/THEsmartHome/blob/main/Satellite1/docs/wake-word.md).

## Getting to know a person on a panel

On a wall panel, **Admin › Personer › Lär känna Lisa** does it all at once. The Satellite1 in the panel's room listens while the panel shows one step at a time: 15 everyday sentences (for *who is speaking*), then *Hej huset* in different tones, close and 4–5 metres away. The panel drives it through the action `thesmarthome.get_to_know`. Nothing is saved unless every step is done; **Avsluta** forgets all of it.

**Optimera väckningsordet** (`thesmarthome.optimize_wake_word`) then builds a new version of *Hej huset* from everyone's recordings. `sensor.thesmarthome_wake_word` shows how far it has come and how long is left. A better version is put in `esphome/thesmarthome/wake-words/` and installed on every Satellite1 at 03:00, or at once if that was chosen (each one restarts, one at a time).

**Without a computer that can train it** (THEaiBrain as an app in Home Assistant, or a computer without a graphics card), the training is done in **Google Colab**, for free on Google's graphics cards. Pressing **Optimera väckningsordet** shows a notification in Home Assistant with a link to the notebook and a code. Paste the code into the notebook and choose **Runtime → Run all**; keep the tab open for about an hour. The notebook fetches the recordings, trains, and sends the new version back to Home Assistant, which uses it only if it is better. Colab reaches Home Assistant through its address on the internet, so this needs Home Assistant Cloud or an external URL. The code works for this one training and for at most a day. The recordings of the wake word are sent to Google for the training.

## Things to know

- The core package sets `http`, `recorder` and `logger`. If your `configuration.yaml` already sets the same options, Home Assistant reports a conflict; the repair shows the error.
- The wall panels log in from their own network with trusted networks. Home Assistant only reads that from `configuration.yaml`, so the integration does not change it. See the comments at the top of the core package.
- Removing the integration leaves the installed files in place so the house keeps working. Delete `/config/packages/thesmarthome/` to remove them.
- Do not edit files under `packages/thesmarthome/`; they are replaced on update. Put your own changes in a package next to it.

## Without HACS

Copy `custom_components/thesmarthome` into `/config/custom_components/` and restart. On Home Assistant OS you can also use the THEsmartHome Setup app from [THEsmartHome-apps](https://github.com/Hemportalen/THEsmartHome-apps).

## Development

The files in `custom_components/thesmarthome/payload/` come from the main THEsmartHome repository. Update them with `scripts/sync-payload.sh /path/to/THEsmartHome` (it also builds the wall panel UI and copies it, the panel installer and agent, and `THEtv.apk` from the newest THEtv release, fetched with `gh`, or from `THETV_APK=/path/to/THEtv.apk`, into `custom_components/thesmarthome/panels/`; Node.js is needed), then run the tests:

```bash
pip install -r requirements_test.txt
pytest
```

`tests/test_brain_chain.py` runs the real THEaiBrain (from the apps repository) and lets a stand-in cloud AI write a suggestion through `ai_task.generate_data`, over HTTP as in a house.

`python scripts/smoke_ha.py` starts a real Home Assistant with THEsmartHome and every module, twice (the first start installs the packages, the second loads them), with a `configuration.yaml` that sets `logger`, `http` and `recorder` itself. Any error in the log fails it. CI runs it on every push; the logs are kept as the run's artifact.

`python scripts/virtual_house.py` is the nearest thing to trying THEsmartHome at home: a real Home Assistant and a real THEaiBrain, a kitchen with a ceiling light and a presence sensor (`tests/virtual_house`) and four weeks of habits. Today the light is still on an hour after it usually goes off and nobody is in the kitchen; the suggestion must show in Home Assistant, written by THEaiBrain (a stand-in Ollama) and by Home Assistant's AI task. With `OPENAI_API_KEY` set (a repository secret in CI), OpenAI's ChatGPT writes it.

Settings that `configuration.yaml` already has are left out of the installed packages (a comment marks each), because Home Assistant refuses a whole package that repeats one.

## License

MIT
