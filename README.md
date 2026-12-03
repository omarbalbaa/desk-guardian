# Desk Guardian

The Arduino monitors the chair with an ultrasonic sensor. Run only one laptop
mode at a time; both modes use the same serial port.
The sketch uses a 5-second departure grace period; upload it to the Uno after
changing the firmware.
Follow-up messages are spaced 25 seconds apart so speech can finish and API
requests do not pile up.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Set `GROQ_API_KEY` in the project `.env` file. GPT-OSS generates short
personalized callouts using your name and the countdown to your next break.

## Run Desk Guardian

The entry point requires your name, the minutes until your next break, and a
language. The serial port is still required to connect to the Arduino:

```powershell
python guardian.py --port COM5 --name Alex --next-break-minutes 25 --language english
```

Choose `arabic` for Saudi Arabic output:

```powershell
python guardian.py --port COM5 --name Alex --next-break-minutes 25 --language arabic
```

English speech uses `canopylabs/orpheus-v1-english`; if Orpheus or WAV playback
fails, the same message is spoken with the local system voice through
`pyttsx3`. Arabic speech uses `canopylabs/orpheus-arabic-saudi`; if it fails,
GPT-OSS generates an English version and the local system voice speaks it.

Optional `.env` settings:

- `GROQ_ENGLISH_TTS_MODEL` (default `canopylabs/orpheus-v1-english`)
- `ORPHEUS_ENGLISH_VOICE` (default `troy`)
- `GROQ_TTS_MODEL` (default `canopylabs/orpheus-arabic-saudi`)
- `ORPHEUS_ARABIC_VOICE` (default `fahad`)

Orpheus usage is metered; check [Groq's current Orpheus documentation](https://console.groq.com/docs/text-to-speech/orpheus)
for pricing and supported voices.

## Commands

While running:

- `break 5` pauses guarding for five minutes.
- `summary` requests another short personalized callout.
- `quit` exits.

For distance calibration, add `--calibrate` to the command.
