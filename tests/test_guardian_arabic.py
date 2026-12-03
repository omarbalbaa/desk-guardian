import threading
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guardian_arabic import ArabicGuardian
from guardian_english import english_fallback


class ArabicGuardianTests(unittest.TestCase):
    def test_arabic_generation_error_uses_personalized_english_fallback(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.request_lock = threading.Lock()
        guardian.closing = False
        guardian.system = "Write Arabic."
        guardian.name = "Alex"
        guardian.build_payload = Mock(
            return_value={
                "event": "left",
                "name": "Alex",
                "next_break_due": False,
                "minutes_until_next_break": 12,
            }
        )
        guardian.generate_message = Mock(side_effect=RuntimeError("API unavailable"))
        guardian.english_fallback = Mock(return_value="Alex! Keep going.")
        guardian.publish_message = Mock()

        with redirect_stdout(StringIO()):
            guardian.ask("left")

        guardian.english_fallback.assert_called_once()
        guardian.publish_message.assert_called_once_with("Alex! Keep going.")

    def test_non_arabic_model_response_is_rejected(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.system = "Write Arabic."
        guardian.generate_message = Mock(return_value="Alex, keep going.")

        with self.assertRaisesRegex(RuntimeError, "no Arabic-script text"):
            guardian.generate_for_event("left", {"name": "Alex"})

    def test_arabic_message_over_limit_is_rejected(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.system = "Write Arabic."
        guardian.generate_message = Mock(return_value="ع" * 201)

        with self.assertRaisesRegex(RuntimeError, "200-character limit"):
            guardian.generate_for_event("left", {"name": "Alex"})

    def test_english_fallback_uses_local_template_if_groq_fails(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.name = "Alex"
        guardian.generate_message = Mock(side_effect=RuntimeError("API unavailable"))

        with redirect_stdout(StringIO()):
            text = guardian.english_fallback(
                {
                    "next_break_due": False,
                    "minutes_until_next_break": 3,
                }
            )

        self.assertEqual(
            text,
            "Alex! Keep it up; your next break is in 3 minutes.",
        )
        guardian.generate_message.assert_called_once()

    def test_arabic_orpheus_failure_falls_back_to_system_speech(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.speak_arabic = Mock(side_effect=RuntimeError("quota exceeded"))
        guardian.english_fallback = Mock(return_value="Alex! Keep going.")
        guardian.publish_message = Mock()
        payload = {"name": "Alex"}

        with redirect_stdout(StringIO()):
            guardian.deliver_message("back", payload, "رجعت أخيراً")

        guardian.english_fallback.assert_called_once_with(payload)
        guardian.publish_message.assert_called_once_with("Alex! Keep going.")

    def test_speaks_arabic_with_configured_orpheus_model_and_voice(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.client = Mock()
        guardian.tts_model = "canopylabs/orpheus-arabic-saudi"
        guardian.tts_voice = "fahad"

        with patch("guardian_arabic.play_orpheus_wav") as play:
            guardian.speak_arabic("رجعت أخيراً")

        play.assert_called_once_with(
            guardian.client,
            "canopylabs/orpheus-arabic-saudi",
            "fahad",
            "رجعت أخيراً",
            "orpheus",
        )

    def test_english_fallback_generation_uses_name_and_countdown(self):
        self.assertEqual(
            english_fallback(
                "Alex", {"next_break_due": False, "minutes_until_next_break": 5}
            ),
            "Alex! Keep it up; your next break is in 5 minutes.",
        )


if __name__ == "__main__":
    unittest.main()
