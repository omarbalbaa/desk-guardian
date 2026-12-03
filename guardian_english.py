"""English Desk Guardian messages and speech."""

import os

from guardian_shared import GuardianRuntime, play_orpheus_wav

TTS_MODEL = os.getenv(
    "GROQ_ENGLISH_TTS_MODEL", "canopylabs/orpheus-v1-english"
)
TTS_VOICE = os.getenv("ORPHEUS_ENGLISH_VOICE", "troy")

ENGLISH_SYSTEM = """You are a casual, upbeat desk companion. The user is \
{name}. Start every message with their exact name followed by an exclamation \
mark, like a quick call across the room. Match the message to the event: for \
"left", warmly ask where they are going, with light curiosity or concern; for \
"away", gently check in that they are still away, considering how long and \
the level; for "back", express relief and say you are glad they returned. \
These event messages should take priority over generic motivation or the \
break countdown. For other events, give brief motivation and mention the \
minutes until their next break; if it is due, say so plainly. Keep it natural \
and concise. No scolding, jokes, productivity lectures, summaries, or extra \
details. Return only the spoken message."""


def english_fallback(name, payload):
    event = payload.get("event")
    if event == "left":
        return f"{name}! Where are you headed?"
    if event == "away":
        return f"{name}! Still away? Hope everything's okay."
    if event == "back":
        return f"{name}! There you are—glad you're back."
    if payload["next_break_due"]:
        return f"{name}! Your next break is due now—nice work getting here."
    minutes = payload["minutes_until_next_break"]
    return f"{name}! Keep it up; your next break is in {minutes:g} minutes."


class EnglishGuardian(GuardianRuntime):
    mode_name = "English GPT-OSS + Orpheus; system speech fallback"

    def __init__(self, port, name, next_break_minutes):
        self.system = ENGLISH_SYSTEM.format(name=name.strip())
        self.tts_model = TTS_MODEL
        self.tts_voice = TTS_VOICE
        super().__init__(port, name, next_break_minutes)

    def fallback_message(self, event, payload):
        return english_fallback(self.name, payload)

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
