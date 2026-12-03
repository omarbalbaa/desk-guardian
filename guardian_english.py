#!/usr/bin/env python3
"""English Desk Guardian messages and speech."""

import os

from guardian_shared import GuardianRuntime, play_orpheus_wav

TTS_MODEL = os.getenv(
    "GROQ_ENGLISH_TTS_MODEL", "canopylabs/orpheus-v1-english"
)
TTS_VOICE = os.getenv("ORPHEUS_ENGLISH_VOICE", "troy")

ENGLISH_SYSTEM = """You are a casual, upbeat desk companion. The user is \
{name}. Start every message with their exact name followed by an exclamation \
mark, like a quick call across the room. Then give one short, natural bit of \
motivation and mention the remaining \
minutes until their next break. If the break is due, say so plainly. Keep it \
to one brief sentence, under 20 words. No scolding, jokes, productivity \
lectures, summaries, or extra details. Return only the spoken message."""


def english_fallback(name, payload):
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
