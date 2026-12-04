import threading
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guardian_arabic import ArabicGuardian


class ArabicGuardianTests(unittest.TestCase):
    def test_constructor_formats_arabic_prompt_with_name(self):
        with patch("guardian_arabic.GuardianRuntime.__init__") as runtime_init:
            guardian = ArabicGuardian("COM5", "Alex", 15)

        self.assertIn("Alex", guardian.system)
        self.assertNotIn("{", guardian.system)
        runtime_init.assert_called_once_with("COM5", "Alex", 15)

    def test_arabic_generation_error_does_not_send_fallback_message(self):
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
        guardian.publish_message = Mock()

        with redirect_stdout(StringIO()) as output:
            guardian.ask("left")

        guardian.publish_message.assert_not_called()
        self.assertIn("API unavailable", output.getvalue())
        self.assertIn("no message sent", output.getvalue())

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

    def test_arabic_orpheus_failure_queues_the_same_arabic_text(self):
        guardian = ArabicGuardian.__new__(ArabicGuardian)
        guardian.speak_arabic = Mock(side_effect=RuntimeError("quota exceeded"))
        guardian.publish_message = Mock()
        payload = {"name": "Alex"}

        with redirect_stdout(StringIO()):
            guardian.deliver_message("back", payload, "رجعت أخيراً")

        guardian.publish_message.assert_called_once_with(
            "رجعت أخيراً", voice_language="ar"
        )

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

if __name__ == "__main__":
    unittest.main()
