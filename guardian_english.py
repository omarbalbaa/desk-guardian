"""English Desk Guardian messages and speech."""

import os

from guardian_shared import GuardianRuntime, play_orpheus_wav

TTS_MODEL = os.getenv(
    "GROQ_ENGLISH_TTS_MODEL", "canopylabs/orpheus-v1-english"
)
TTS_VOICE = os.getenv("ORPHEUS_ENGLISH_VOICE", "troy")

ENGLISH_SYSTEM = """You are a casual, upbeat desk companion. The user is \
{name}. Start every message by shouting their name in uppercase followed by \
an exclamation mark. Casually remind them that they still have work to do and \
include the number of minutes until their next break from the supplied \
countdown. If the break is due, say it is due now. For "left", "away", or \
"back" events, briefly acknowledge the event, but always include the work \
and break reminder. Keep it natural and concise. No scolding, jokes, \
productivity lectures, summaries, or extra details. Return only the spoken \
message."""
class EnglishGuardian(GuardianRuntime):
    mode_name = "English GPT-OSS + Orpheus; system speech fallback"

    def __init__(self, port, name, next_break_minutes):
        self.system = ENGLISH_SYSTEM.format(name=name.strip())
        self.tts_model = TTS_MODEL
        self.tts_voice = TTS_VOICE
        super().__init__(port, name, next_break_minutes)

    def deliver_message(self, event, payload, text):
        try:
            self.speak_english(text)
        except Exception as error:
            print(f"[english tts error] {error}; using system speech")
            self.publish_message(text)
        else:
            print(f"[tts:orpheus] English audio played with voice '{self.tts_voice}'")
            self.publish_message(text, speak=False)

    def speak_english(self, text):
        play_orpheus_wav(
            self.client,
            self.tts_model,
            self.tts_voice,
            f"[cheerfully calling out] {text}",
            "orpheus",
        )
