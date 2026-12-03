import queue
import threading
import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import guardian as guardian_module
from guardian import Guardian


class GuardianMessageTests(unittest.TestCase):
    def setUp(self):
        self.guardian = Guardian.__new__(Guardian)
        self.guardian.breaks_today = 2
        self.guardian.client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=Mock(
                        return_value=SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(content="Where'd you dash off to?"),
                                    finish_reason="stop",
                                )
                            ]
                        )
                    )
                )
            )
        )

    def test_gpt_oss_request_uses_low_reasoning_and_user_prompt(self):
        text = self.guardian.generate_message(
            "Speak naturally.",
            {"event": "left", "recent_lines": ["A previous line"]},
        )

        self.assertEqual(text, "Where'd you dash off to?")
        kwargs = self.guardian.client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["reasoning_effort"], "low")
        self.assertEqual(kwargs["max_completion_tokens"], 1024)
        self.assertFalse(kwargs["include_reasoning"])
        self.assertEqual(len(kwargs["messages"]), 1)
        self.assertEqual(kwargs["messages"][0]["role"], "user")
        self.assertIn("A previous line", kwargs["messages"][0]["content"])

    def test_empty_model_response_reports_finish_reason(self):
        self.guardian.client.chat.completions.create.return_value = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=""),
                    finish_reason="length",
                )
            ]
        )

        with self.assertRaisesRegex(RuntimeError, "finish_reason='length'"):
            self.guardian.generate_message("Speak naturally.", {"event": "left"})

    def test_fallback_avoids_recent_line_and_includes_away_duration(self):
        recent_line = "You've been away 2.5 minutes; your desk is starting to miss you."
        payload = {
            "away_minutes": 2.5,
            "breaks_today": 2,
            "recent_lines": [recent_line],
        }

        with patch("guardian.random.choice", side_effect=lambda choices: choices[0]):
            text = self.guardian.fallback_message("away", payload)

        self.assertNotEqual(text, recent_line)
        self.assertIn("2.5 minutes", text)

    def test_shutdown_drains_and_speaks_every_queued_message(self):
        engine = SimpleNamespace(
            setProperty=Mock(),
            say=Mock(),
            runAndWait=Mock(),
        )
        self.guardian.speech = queue.Queue()
        self.guardian.speech.put("First message")
        self.guardian.speech.put("Second message")
        self.guardian.request_lock = threading.Lock()
        self.guardian.shutdown_lock = threading.Lock()
        self.guardian.closing = False
        self.guardian.closed = False
        self.guardian.speech_thread = threading.Thread(
            target=self.guardian._speech_worker,
            daemon=True,
        )

        with patch.object(
            guardian_module,
            "pyttsx3",
            SimpleNamespace(init=Mock(return_value=engine)),
        ), redirect_stdout(StringIO()):
            self.guardian.speech_thread.start()
            self.guardian.shutdown()

        self.assertEqual(engine.say.call_count, 2)
        self.assertEqual(engine.runAndWait.call_count, 2)
        self.assertFalse(self.guardian.speech_thread.is_alive())
        self.assertEqual(self.guardian.speech.unfinished_tasks, 0)


if __name__ == "__main__":
    unittest.main()
