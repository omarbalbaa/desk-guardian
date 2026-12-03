#!/usr/bin/env python3
"""Arabic Saudi speech mode for Desk Guardian."""

import os
import tempfile

from dotenv import load_dotenv

from guardian import Guardian, build_parser

load_dotenv()

TTS_MODEL = os.getenv("GROQ_TTS_MODEL", "canopylabs/orpheus-arabic-saudi")
TTS_VOICE = os.getenv("ORPHEUS_ARABIC_VOICE", "fahad")

ARABIC_SYSTEM_TEMPLATE = """You are the user's desk companion, with the personality \
of {persona}. Write a natural, conversational message in spoken Saudi Arabic \
using Arabic script. Sound like someone who knows this workday, not an alert \
system or a translation. React specifically to the event and use relevant \
details such as time away, breaks, escalation level, and recent lines. Vary \
your phrasing. Be warm and witty, never insulting. Add light diacritics only \
where they help pronunciation. Return only the spoken message, no labels, \
emojis, or stage directions. Keep ordinary messages under 150 characters and \
daily summaries under 190 characters. For "left", react to the first \
departure; for "away", make a fresh follow-up; for "back", welcome the user \
and acknowledge how long they were gone."""


class ArabicGuardian(Guardian):
    mode_name = "Arabic GPT-OSS + Orpheus; English pyttsx3 fallback"

    def __init__(self, port, persona):
        self.arabic_system = ARABIC_SYSTEM_TEMPLATE
        self.tts_model = TTS_MODEL
        self.tts_voice = TTS_VOICE
        super().__init__(port, persona)
        self.arabic_system = ARABIC_SYSTEM_TEMPLATE.format(
            persona=self.persona_description
        )

    def set_persona(self, name):
        super().set_persona(name)
        self.arabic_system = ARABIC_SYSTEM_TEMPLATE.format(
            persona=self.persona_description
        )

    def ask(self, event, **ctx):
        if self.closing:
            return
        if not self.request_lock.acquire(blocking=False):
            print("[llm busy] Previous message is still being generated; skipping this prompt")
            return

        try:
            if self.closing:
                return
            payload = self.build_payload(event, ctx)
            try:
                arabic_text = self.generate_message(self.arabic_system, payload)
                if not any("\u0621" <= char <= "\u064a" for char in arabic_text):
                    raise RuntimeError("GPT-OSS returned no Arabic-script text")
            except Exception as e:
                print(f"[llm error] Arabic message generation failed: {e}")
                self.publish_message(self.english_fallback(event, payload))
                return

            if len(arabic_text) > 200:
                print("[arabic tts] Message exceeded the 200-character input limit")
                self.publish_message(self.english_fallback(event, payload))
                return

            self.deliver_arabic(event, payload, arabic_text)
        finally:
            self.request_lock.release()

    def deliver_arabic(self, event, payload, arabic_text):
        try:
            self.speak_arabic(arabic_text)
        except Exception as e:
            print(f"[arabic tts error] {e}; falling back to English pyttsx3")
            self.publish_message(self.english_fallback(event, payload))
        else:
            print(f"[tts:orpheus] Arabic audio played with voice '{self.tts_voice}'")
            self.publish_message(arabic_text, speak=False)

    def english_fallback(self, event, payload):
        try:
            return self.generate_message(self.system, payload)
        except Exception as e:
            print(f"[llm error] English fallback generation failed: {e}")
            return self.fallback_message(event, payload)

    def speak_arabic(self, text):
        if os.name != "nt":
            raise RuntimeError("Orpheus WAV playback is currently supported on Windows")

        response = self.client.audio.speech.create(
            model=self.tts_model,
            voice=self.tts_voice,
            input=text,
            response_format="wav",
        )

        import winsound

        with tempfile.TemporaryDirectory() as temp_dir:
            audio_path = os.path.join(temp_dir, "guardian-arabic.wav")
            response.write_to_file(audio_path)
            if os.path.getsize(audio_path) < 44:
                raise RuntimeError("Orpheus returned an empty or invalid WAV file")
            winsound.PlaySound(audio_path, winsound.SND_FILENAME)


def main():
    args = build_parser().parse_args()
    guardian = ArabicGuardian(args.port, args.persona)
    try:
        guardian.run(args.calibrate)
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        guardian.shutdown()


if __name__ == "__main__":
    main()
