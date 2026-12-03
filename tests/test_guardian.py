import asyncio
import queue
import threading
import unittest
import wave
from contextlib import redirect_stdout
from io import StringIO
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import guardian as entrypoint
from guardian_english import EnglishGuardian, english_fallback
from guardian_shared import (
    GuardianRuntime,
    _synthesize_with_onecore,
    find_arabic_voice,
    play_orpheus_wav,
)


class GuardianMessageTests(unittest.TestCase):
    def setUp(self):
        self.guardian = GuardianRuntime.__new__(GuardianRuntime)
        self.guardian.breaks_today = 2
        self.guardian.client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=Mock(
                        return_value=SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(content="Alex! Keep going; 12 minutes to your break."),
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
            "Call the user by name.",
            {
                "event": "left",
                "name": "Alex",
                "minutes_until_next_break": 12,
                "recent_lines": ["A previous line"],
            },
        )

        self.assertEqual(text, "Alex! Keep going; 12 minutes to your break.")
        kwargs = self.guardian.client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["reasoning_effort"], "low")
        self.assertEqual(kwargs["max_completion_tokens"], 1024)
        self.assertFalse(kwargs["include_reasoning"])
        self.assertEqual(len(kwargs["messages"]), 1)
        self.assertEqual(kwargs["messages"][0]["role"], "user")
        self.assertIn("A previous line", kwargs["messages"][0]["content"])
        self.assertIn("12", kwargs["messages"][0]["content"])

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
            self.guardian.generate_message("Call the user by name.", {"event": "left"})

    def test_build_payload_calculates_countdown_from_deadline(self):
        guardian = GuardianRuntime.__new__(GuardianRuntime)
        guardian.name = "Alex"
        guardian.next_break_at = 120
        guardian.breaks_today = 1
        guardian.recent = []
        guardian.recent_lock = threading.Lock()

        with patch("guardian_shared.time.monotonic", return_value=90):
            payload = guardian.build_payload("left", {})

        self.assertEqual(payload["name"], "Alex")
        self.assertEqual(payload["minutes_until_next_break"], 0.5)
        self.assertFalse(payload["next_break_due"])

    def test_countdown_resets_after_manual_break(self):
        guardian = GuardianRuntime.__new__(GuardianRuntime)
        guardian.break_until = 100
        guardian.break_interval_seconds = 60
        guardian.away_since = None
        guardian.send = Mock()

        with (
            patch("guardian_shared.time.time", return_value=101),
            patch("guardian_shared.time.monotonic", return_value=500),
        ):
            guardian.tick()

        self.assertEqual(guardian.next_break_at, 560)
        guardian.send.assert_called_once_with("BREAK:0")

    def test_english_fallback_uses_name_and_countdown(self):
        self.assertEqual(
            english_fallback(
                "Alex", {"next_break_due": False, "minutes_until_next_break": 12}
            ),
            "Alex! Keep it up; your next break is in 12 minutes.",
        )

    def test_english_fallback_says_when_break_is_due(self):
        self.assertEqual(
            english_fallback(
                "Alex", {"next_break_due": True, "minutes_until_next_break": 0}
            ),
            "Alex! Your next break is due now—nice work getting here.",
        )

    def test_english_fallback_reflects_departure_and_return_events(self):
        self.assertEqual(
            english_fallback("Alex", {"event": "left"}),
            "Alex! Where are you headed?",
        )
        self.assertEqual(
            english_fallback("Alex", {"event": "back"}),
            "Alex! There you are—glad you're back.",
        )

    def test_english_orpheus_failure_queues_system_speech(self):
        guardian = EnglishGuardian.__new__(EnglishGuardian)
        guardian.speak_english = Mock(side_effect=RuntimeError("TTS unavailable"))
        guardian.publish_message = Mock()

        with redirect_stdout(StringIO()):
            guardian.deliver_message(
                "left", {}, "Alex! Keep going; 12 minutes until your break."
            )

        guardian.publish_message.assert_called_once_with(
            "Alex! Keep going; 12 minutes until your break."
        )

    def test_english_speech_uses_configured_orpheus_model_and_voice(self):
        guardian = EnglishGuardian.__new__(EnglishGuardian)
        guardian.client = Mock()
        guardian.tts_model = "canopylabs/orpheus-v1-english"
        guardian.tts_voice = "troy"

        with patch("guardian_english.play_orpheus_wav") as play:
            guardian.speak_english("Alex! Keep it up.")

        play.assert_called_once_with(
            guardian.client,
            "canopylabs/orpheus-v1-english",
            "troy",
            "[cheerfully calling out] Alex! Keep it up.",
            "orpheus",
        )

    def test_orpheus_invalid_wav_is_rejected(self):
        response = Mock()

        def write_invalid_wave(path):
            with wave.open(path, "wb") as audio_file:
                audio_file.setnchannels(1)
                audio_file.setsampwidth(2)
                audio_file.setframerate(4)
                audio_file.writeframes(b"\x01\x00" * 8)

        response.write_to_file.side_effect = write_invalid_wave
        client = SimpleNamespace(
            audio=SimpleNamespace(
                speech=SimpleNamespace(create=Mock(return_value=response))
            )
        )
        fake_winsound = SimpleNamespace(SND_FILENAME=1, PlaySound=Mock())

        with patch.dict("sys.modules", {"winsound": fake_winsound}):
            with self.assertRaisesRegex(RuntimeError, "sample rate"):
                play_orpheus_wav(
                    client,
                    "canopylabs/orpheus-v1-english",
                    "troy",
                    "Alex! Keep going.",
                    "orpheus",
                )

        fake_winsound.PlaySound.assert_not_called()

    def test_onecore_synthesis_closes_streams_after_reading_audio(self):
        voice = SimpleNamespace(language="ar-SA", display_name="Arabic")
        stream = SimpleNamespace(
            size=4,
            get_input_stream_at=Mock(return_value=object()),
            close=Mock(),
        )
        readers = []

        class FakeSpeechSynthesizer:
            all_voices = [voice]

            def __init__(self):
                self.voice = None

            async def synthesize_text_to_stream_async(self, text):
                return stream

        class FakeDataReader:
            def __init__(self, input_stream):
                self.close = Mock()
                readers.append(self)

            async def load_async(self, size):
                self.size = size

            def read_bytes(self, audio_data):
                audio_data[:] = b"RIFF"

        speechsynthesis = ModuleType("winrt.windows.media.speechsynthesis")
        speechsynthesis.SpeechSynthesizer = FakeSpeechSynthesizer
        streams = ModuleType("winrt.windows.storage.streams")
        streams.DataReader = FakeDataReader

        with patch.dict(
            "sys.modules",
            {
                "winrt": ModuleType("winrt"),
                "winrt.windows": ModuleType("winrt.windows"),
                "winrt.windows.media": ModuleType("winrt.windows.media"),
                "winrt.windows.media.speechsynthesis": speechsynthesis,
                "winrt.windows.storage": ModuleType("winrt.windows.storage"),
                "winrt.windows.storage.streams": streams,
            },
        ):
            voice_name, audio_data = asyncio.run(
                _synthesize_with_onecore("مرحبا")
            )

        self.assertEqual((voice_name, audio_data), ("Arabic", b"RIFF"))
        readers[0].close.assert_called_once_with()
        stream.close.assert_called_once_with()

    def test_shutdown_drains_and_speaks_every_queued_message(self):
        engine = SimpleNamespace(
            setProperty=Mock(),
            getProperty=Mock(return_value="default"),
            say=Mock(),
            runAndWait=Mock(),
        )
        guardian = GuardianRuntime.__new__(GuardianRuntime)
        guardian.speech = queue.Queue()
        guardian.speech.put(("First message", None))
        guardian.speech.put(("Second message", None))
        guardian.request_lock = threading.Lock()
        guardian.shutdown_lock = threading.Lock()
        guardian.closing = False
        guardian.closed = False
        guardian.speech_thread = threading.Thread(
            target=guardian._speech_worker,
            daemon=True,
        )

        with patch(
            "guardian_shared.pyttsx3",
            SimpleNamespace(init=Mock(return_value=engine)),
        ), redirect_stdout(StringIO()):
            guardian.speech_thread.start()
            guardian.shutdown()

        self.assertEqual(engine.say.call_count, 2)
        self.assertEqual(engine.runAndWait.call_count, 2)
        self.assertFalse(guardian.speech_thread.is_alive())
        self.assertEqual(guardian.speech.unfinished_tasks, 0)

    def test_speech_worker_selects_an_arabic_system_voice(self):
        arabic_voice = SimpleNamespace(
            id="arabic-voice",
            name="Arabic",
            languages=[b"\x05ar-SA"],
        )
        engine = SimpleNamespace(
            setProperty=Mock(),
            getProperty=Mock(
                side_effect=lambda name: (
                    "default" if name == "voice" else [arabic_voice]
                )
            ),
            say=Mock(),
            runAndWait=Mock(),
        )
        guardian = GuardianRuntime.__new__(GuardianRuntime)
        guardian.speech = queue.Queue()
        guardian.speech.put(("مرحباً يا أليكس", "ar"))
        guardian.speech.put(None)

        with patch(
            "guardian_shared.pyttsx3",
            SimpleNamespace(init=Mock(return_value=engine)),
        ), redirect_stdout(StringIO()):
            guardian._speech_worker()

        engine.setProperty.assert_any_call("voice", "arabic-voice")
        engine.say.assert_called_once_with("مرحباً يا أليكس")

    def test_missing_arabic_system_voice_is_reported(self):
        engine = SimpleNamespace(
            getProperty=Mock(return_value=[
                SimpleNamespace(id="english", name="English", languages=[b"\x05en-US"])
            ])
        )

        with self.assertRaisesRegex(RuntimeError, "No Arabic system speech voice"):
            find_arabic_voice(engine)

    def test_sapi_missing_arabic_voice_uses_windows_onecore(self):
        engine = SimpleNamespace(
            setProperty=Mock(),
            getProperty=Mock(
                side_effect=lambda name: (
                    "default"
                    if name == "voice"
                    else [
                        SimpleNamespace(
                            id="english",
                            name="English",
                            languages=["en-US"],
                        )
                    ]
                )
            ),
            say=Mock(),
            runAndWait=Mock(),
        )
        guardian = GuardianRuntime.__new__(GuardianRuntime)
        guardian.speech = queue.Queue()
        guardian.speech.put(("مرحباً يا عمر", "ar"))
        guardian.speech.put(None)

        with (
            patch(
                "guardian_shared.pyttsx3",
                SimpleNamespace(init=Mock(return_value=engine)),
            ),
            patch("guardian_shared.speak_arabic_onecore") as speak_onecore,
            redirect_stdout(StringIO()),
        ):
            guardian._speech_worker()

        speak_onecore.assert_called_once_with("مرحباً يا عمر")
        engine.say.assert_not_called()


class EntryPointTests(unittest.TestCase):
    def test_entrypoint_dispatches_selected_language_and_inputs(self):
        english = Mock()
        arabic = Mock()
        with (
            patch.object(entrypoint, "EnglishGuardian", return_value=english) as english_type,
            patch.object(entrypoint, "ArabicGuardian", return_value=arabic),
        ):
            entrypoint.main(
                [
                    "--port",
                    "COM5",
                    "--name",
                    "Alex",
                    "--next-break-minutes",
                    "12",
                    "--language",
                    "english",
                ]
            )

        english_type.assert_called_once_with("COM5", "Alex", 12.0)
        english.run.assert_called_once_with(False)
        english.shutdown.assert_called_once()
        arabic.run.assert_not_called()

    def test_entrypoint_dispatches_arabic_mode(self):
        arabic = Mock()
        with patch.object(
            entrypoint, "ArabicGuardian", return_value=arabic
        ) as arabic_type:
            entrypoint.main(
                [
                    "--port",
                    "COM5",
                    "--name",
                    "Alex",
                    "--next-break-minutes",
                    "12",
                    "--language",
                    "arabic",
                ]
            )

        arabic_type.assert_called_once_with("COM5", "Alex", 12.0)
        arabic.run.assert_called_once_with(False)
        arabic.shutdown.assert_called_once()

    def test_next_break_minutes_must_be_positive(self):
        with self.assertRaises(SystemExit):
            entrypoint.build_parser().parse_args(
                [
                    "--port",
                    "COM5",
                    "--name",
                    "Alex",
                    "--next-break-minutes",
                    "0",
                    "--language",
                    "english",
                ]
            )


if __name__ == "__main__":
    unittest.main()
