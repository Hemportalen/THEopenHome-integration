# assistant

Local AI and the Assist pipeline: speech to text, conversation agent, text to speech.

| File | What it does |
|---|---|
| [theopenhome_assistant.yaml](theopenhome_assistant.yaml) | `script.theopenhome_assistant_say` speaks on a room's ceiling speakers, `script.theopenhome_assistant_ask` asks the AI and returns the answer, and `sensor.theopenhome_assistant_suggestion` holds a short suggestion for the panels' Home page. |

The AI runs in Ollama on the house's own computer (a Mac Studio). The Ollama integration, Whisper, Piper and the voice pipeline are set up in Home Assistant; the steps are at the top of the YAML file.
