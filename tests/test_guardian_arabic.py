import unittest
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guardian_arabic import ArabicGuardian


class ArabicFallbackTests(unittest.TestCase):
    def test_orpheus_failure_uses_personalized_english_and_local_speech(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.speak_arabic = Mock(side_effect=RuntimeError("quota exceeded"))
        guardian.english_fallback = Mock(return_value="Your chair was getting lonely.")
        guardian.publish_message = Mock()
        payload = {"event": "back", "away_minutes": 4.0}

        guardian.deliver_arabic("back", payload, "رجعت أخيراً")

        guardian.english_fallback.assert_called_once_with("back", payload)
        guardian.publish_message.assert_called_once_with(
            "Your chair was getting lonely."
        )

    def test_arabic_generation_error_attempts_personalized_english(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.request_lock = threading.Lock()
        guardian.closing = False
        guardian.arabic_system = "Write Saudi Arabic."
        guardian.system = "Write natural English."
        guardian.build_payload = Mock(return_value={"event": "left"})
        guardian.generate_message = Mock(
            side_effect=[RuntimeError("Arabic generation failed"), "Where'd you dash off to?"]
        )
        guardian.publish_message = Mock()

        guardian.ask("left")

        self.assertEqual(guardian.generate_message.call_count, 2)
        guardian.publish_message.assert_called_once_with("Where'd you dash off to?")

    def test_english_fallback_uses_local_template_if_groq_fails(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.system = "Use a natural English voice."
        guardian.generate_message = Mock(side_effect=RuntimeError("API unavailable"))
        guardian.fallback_message = Mock(return_value="You have been away for a while.")

        text = guardian.english_fallback("away", {"away_minutes": 3.0})

        self.assertEqual(text, "You have been away for a while.")
        guardian.fallback_message.assert_called_once_with(
            "away", {"away_minutes": 3.0}
        )

    def test_speaks_arabic_with_configured_orpheus_model_and_voice(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.tts_model = "canopylabs/orpheus-arabic-saudi"
        guardian.tts_voice = "fahad"
        audio_response = Mock()

        def write_wave(path):
            with open(path, "wb") as audio_file:
                audio_file.write(b"\0" * 44)

        audio_response.write_to_file.side_effect = write_wave
        create = Mock(return_value=audio_response)
        guardian.client = SimpleNamespace(
            audio=SimpleNamespace(speech=SimpleNamespace(create=create))
        )
        fake_winsound = SimpleNamespace(SND_FILENAME=1, PlaySound=Mock())

        with patch.dict("sys.modules", {"winsound": fake_winsound}):
            guardian.speak_arabic("رجعت أخيراً")

        create.assert_called_once_with(
            model="canopylabs/orpheus-arabic-saudi",
            voice="fahad",
            input="رجعت أخيراً",
            response_format="wav",
        )
        fake_winsound.PlaySound.assert_called_once()


if __name__ == "__main__":
    unittest.main()
