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

Set `GROQ_API_KEY` in the project `.env` file. Both modes use
`openai/gpt-oss-20b` for personalized text.

## English mode

GPT-OSS writes contextual English messages, which are spoken locally with
`pyttsx3`:

```powershell
python guardian.py --port COM5
```

## Arabic mode

GPT-OSS writes conversational Saudi Arabic and Orpheus speaks it. If Orpheus
TTS or WAV playback fails, the same running process asks GPT-OSS for a
personalized English version and speaks it with `pyttsx3`. If chat generation
also fails, it uses an event-aware local fallback message.

```powershell
python guardian_arabic.py --port COM5
```

The Arabic TTS model and voice can be changed with `GROQ_TTS_MODEL` and
`ORPHEUS_ARABIC_VOICE` in `.env`. The default voice is `fahad`.
Orpheus usage is metered; check [Groq's current Orpheus documentation](https://console.groq.com/docs/text-to-speech/orpheus)
for pricing, supported voices, and account limits.

## Commands

While either mode is running:

- `break 5` pauses guarding for five minutes.
- `persona pirate` changes the personality.
- `summary` gives an end-of-day verdict.
- `quit` exits.

For distance calibration, run either script with `--calibrate`.
