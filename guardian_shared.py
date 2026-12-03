import json
import math
import os
import queue
import re
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime

import serial
from dotenv import load_dotenv
from groq import Groq

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

load_dotenv()

MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
MAX_COMPLETION_TOKENS = 1024


def find_arabic_voice(engine):
    language_pattern = re.compile(
        r"(?:^|[^a-z])(?:ar(?:[-_]|$)|arabic)(?:[^a-z]|$)",
        re.IGNORECASE,
    )
    for voice in engine.getProperty("voices"):
        details = [str(getattr(voice, "id", "")), str(getattr(voice, "name", ""))]
        for voice_language in getattr(voice, "languages", ()):
            if isinstance(voice_language, bytes):
                voice_language = voice_language.decode("utf-8", errors="ignore")
            details.append(str(voice_language))
        if any(language_pattern.search(detail) for detail in details):
            return voice.id
    raise RuntimeError(
        "No Arabic system speech voice is installed. "
        "Install an Arabic Windows speech voice and try again."
    )


def play_wav_file(audio_path, label):
    import winsound

    with wave.open(audio_path, "rb") as audio_file:
        frame_count = audio_file.getnframes()
        frame_rate = audio_file.getframerate()
        channels = audio_file.getnchannels()
        sample_width = audio_file.getsampwidth()
        if audio_file.getcomptype() != "NONE" or frame_count == 0:
            raise RuntimeError("Speech engine returned an empty or unsupported WAV file")
        if not 8000 <= frame_rate <= 192000:
            raise RuntimeError(
                f"Speech WAV has an implausible sample rate ({frame_rate} Hz)"
            )
        if channels not in (1, 2) or sample_width not in (1, 2, 3, 4):
            raise RuntimeError(
                "Speech WAV has unsupported PCM parameters "
                f"({channels} channels, {sample_width} bytes per sample)"
            )
        duration = frame_count / frame_rate
        if duration > 60:
            raise RuntimeError(
                f"Speech WAV duration is implausible ({duration:.1f}s)"
            )
    print(
        f"[tts:{label}] Playing {duration:.1f}s WAV "
        f"({os.path.getsize(audio_path)} bytes, "
        f"{frame_rate} Hz, {channels} channel(s), {sample_width * 8}-bit PCM)"
    )
    winsound.PlaySound(audio_path, winsound.SND_FILENAME)


def play_orpheus_wav(client, model, voice, text, label):
    if os.name != "nt":
        raise RuntimeError("Orpheus WAV playback is currently supported on Windows")

    response = client.audio.speech.create(
        model=model,
        voice=voice,
        input=text,
        response_format="wav",
    )

    with tempfile.TemporaryDirectory() as temp_dir:
        audio_path = os.path.join(temp_dir, "guardian-speech.wav")
        response.write_to_file(audio_path)
        play_wav_file(audio_path, label)


async def _synthesize_with_onecore(text):
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import DataReader

    voices = [
        voice
        for voice in SpeechSynthesizer.all_voices
        if voice.language.lower().startswith("ar")
    ]
    if not voices:
        raise RuntimeError("Windows OneCore has no installed Arabic speech voices")

    voice = next(
        (candidate for candidate in voices if candidate.language.lower() == "ar-sa"),
        voices[0],
    )
    synthesizer = SpeechSynthesizer()
    synthesizer.voice = voice
    stream = await synthesizer.synthesize_text_to_stream_async(text)
    reader = None
    try:
        reader = DataReader(stream.get_input_stream_at(0))
        await reader.load_async(stream.size)
        audio_data = bytearray(stream.size)
        reader.read_bytes(audio_data)
    finally:
        try:
            if reader is not None:
                reader.close()
        finally:
            stream.close()
    return voice.display_name, bytes(audio_data)


def speak_arabic_onecore(text):
    if os.name != "nt":
        raise RuntimeError("Windows OneCore speech is only available on Windows")

    import asyncio

    voice_name, audio_data = asyncio.run(_synthesize_with_onecore(text))
    with tempfile.TemporaryDirectory() as temp_dir:
        audio_path = os.path.join(temp_dir, "guardian-arabic-local.wav")
        with open(audio_path, "wb") as audio_file:
            audio_file.write(audio_data)
        print(f"[tts:onecore] Using installed Arabic voice '{voice_name}'")
        play_wav_file(audio_path, "onecore-arabic")


class GuardianRuntime:
    mode_name = "Guardian"

    def __init__(self, port, name, next_break_minutes):
        if not math.isfinite(next_break_minutes) or next_break_minutes <= 0:
            raise ValueError("next_break_minutes must be a positive finite number")
        if not name.strip():
            raise ValueError("name must not be empty")

        self.name = name.strip()
        self.break_interval_seconds = next_break_minutes * 60
        self.next_break_at = time.monotonic() + self.break_interval_seconds
        self.ser = serial.Serial(port, 9600, timeout=0.1)
        time.sleep(2)
        self.client = Groq()

        self.recent = []
        self.recent_lock = threading.Lock()
        self.request_lock = threading.Lock()
        self.breaks_today = 0
        self.total_away = 0.0
        self.away_since = None
        self.last_escalation = 0.0
        self.level = 1
        self.break_until = None

        self.speech = queue.Queue()
        self.commands = queue.Queue()
        self.closing = False
        self.closed = False
        self.shutdown_lock = threading.Lock()
        self.speech_thread = threading.Thread(
            target=self._speech_worker, daemon=True
        )
        self.speech_thread.start()
        threading.Thread(target=self._keyboard_worker, daemon=True).start()

    def build_payload(self, event, ctx):
        with self.recent_lock:
            recent_lines = self.recent[-5:]
        seconds_until_break = max(0.0, self.next_break_at - time.monotonic())
        payload = {
            "event": event,
            "time": datetime.now().strftime("%H:%M"),
            "name": self.name,
            "minutes_until_next_break": round(seconds_until_break / 60, 1),
            "next_break_due": seconds_until_break == 0,
            "breaks_today": self.breaks_today,
            "recent_lines": recent_lines,
            **ctx,
        }
        return payload

    def generate_message(self, instructions, payload):
        prompt = (
            f"{instructions}\n\n"
            "Use this event context to write the message:\n"
            f"{json.dumps(payload, ensure_ascii=False)}"
        )
        response = self.client.chat.completions.create(
            model=MODEL,
            max_completion_tokens=MAX_COMPLETION_TOKENS,
            reasoning_effort="low",
            include_reasoning=False,
            temperature=0.8,
            top_p=0.95,
            messages=[{"role": "user", "content": prompt}],
        )
        if not response.choices:
            raise RuntimeError("Groq returned no chat choices")
        choice = response.choices[0]
        text = choice.message.content
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError(
                f"Groq returned empty text (finish_reason={choice.finish_reason!r})"
            )
        return text.strip()

    def fallback_message(self, event, payload):
        name = payload["name"]
        if payload["next_break_due"]:
            return f"{name}! Keep going—you've earned your next break."
        minutes = payload["minutes_until_next_break"]
        return (
            f"{name}! Keep it up; your next break is in "
            f"{minutes:g} minutes."
        )

    def generation_fallback(self, event, payload):
        return self.fallback_message(event, payload)

    def deliver_message(self, event, payload, text):
        raise NotImplementedError

    def publish_message(self, text, speak=True, voice_language=None):
        with self.recent_lock:
            self.recent.append(text)
            del self.recent[:-20]
        print(f"[guardian] {text}")
        if speak:
            self.speech.put((text, voice_language))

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
                text = self.generate_for_event(event, payload)
            except Exception as error:
                print(f"[llm error] {error}")
                text = self.generation_fallback(event, payload)
                self.publish_message(text)
                return
            self.deliver_message(event, payload, text)
        finally:
            self.request_lock.release()

    def generate_for_event(self, event, payload):
        return self.generate_message(self.system, payload)

    def ask_async(self, event, **ctx):
        threading.Thread(target=self.ask, args=(event,), kwargs=ctx, daemon=True).start()

    def _speech_worker(self):
        engine = None
        default_voice = None
        if pyttsx3:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 175)
                default_voice = engine.getProperty("voice")
            except Exception as error:
                print(f"[tts disabled] {error}")
        while True:
            item = self.speech.get()
            try:
                if item is None:
                    return
                text, voice_language = item
                if engine:
                    try:
                        voice_id = (
                            find_arabic_voice(engine)
                            if voice_language == "ar"
                            else default_voice
                        )
                    except RuntimeError as error:
                        if voice_language != "ar":
                            raise
                        print(
                            f"[tts:system] {error}; trying Windows OneCore speech"
                        )
                        speak_arabic_onecore(text)
                        continue
                    if voice_id:
                        engine.setProperty("voice", voice_id)
                    print("[tts:system] Playing queued message")
                    engine.say(text)
                    engine.runAndWait()
                    print("[tts:system] Playback finished")
                elif voice_language == "ar":
                    speak_arabic_onecore(text)
                else:
                    print(f"[tts unavailable] Could not speak: {text}")
            except Exception as error:
                print(f"[tts error] {error}")
            finally:
                self.speech.task_done()

    def shutdown(self):
        with self.shutdown_lock:
            if self.closed:
                return
            self.closed = True

        self.closing = True
        with self.request_lock:
            pass
        if not self.speech.empty():
            print(f"[shutdown] Finishing {self.speech.qsize()} queued speech item(s)")
        self.speech.put(None)
        self.speech.join()
        self.speech_thread.join()

    def _keyboard_worker(self):
        for line in sys.stdin:
            self.commands.put(line.strip())

    def handle_command(self, command):
        parts = command.split(maxsplit=1)
        if not parts:
            return
        if parts[0] == "break":
            try:
                minutes = float(parts[1]) if len(parts) > 1 else 5
            except ValueError:
                print("usage: break MINUTES")
                return
            if not math.isfinite(minutes) or minutes <= 0:
                print("break duration must be a positive number of minutes")
                return
            self.break_until = time.time() + minutes * 60
            self.breaks_today += 1
            self.send("BREAK:1")
            print(f"[break] guarding paused for {minutes:g} min")
        elif parts[0] == "summary":
            self.ask_async(
                "daily_summary",
                total_minutes_away=round(self.total_away / 60, 1),
            )
        elif parts[0] == "quit":
            raise KeyboardInterrupt
        else:
            print("commands: break MINUTES | summary | quit")

    def send(self, line):
        self.ser.write((line + "\n").encode())

    def handle_line(self, line, calibrate=False):
        if line.startswith("DIST:"):
            if calibrate:
                print(f"distance: {line[5:]} cm")
        elif line == "EVENT:GRACE":
            print("[state] you moved away... grace period")
        elif line == "EVENT:LEFT":
            self.away_since = self.last_escalation = time.time()
            self.level = 1
            self.send("LEVEL:1")
            print("[state] AWAY")
            self.ask_async("left", level=1, away_minutes=0)
        elif line == "EVENT:BACK" and self.away_since is not None:
            gone = time.time() - self.away_since
            self.total_away += gone
            self.away_since = None
            print(f"[state] back after {gone:.0f}s")
            self.ask_async(
                "back",
                level=self.level,
                away_minutes=round(gone / 60, 1),
            )

    def tick(self):
        now = time.time()

        if self.break_until and now >= self.break_until:
            self.break_until = None
            self.send("BREAK:0")
            self.next_break_at = time.monotonic() + self.break_interval_seconds
            print("[break] over, guarding resumed")

        if self.away_since is not None and now - self.last_escalation >= 25:
            self.last_escalation = now
            self.level = min(5, self.level + 1)
            self.send(f"LEVEL:{self.level}")
            self.ask_async(
                "away",
                level=self.level,
                away_minutes=round((now - self.away_since) / 60, 1),
            )

    def run(self, calibrate=False):
        print(
            f"Desk Guardian ({self.mode_name}) running. "
            "Type 'break 5', 'summary' or 'quit'."
        )
        while True:
            raw = self.ser.readline().decode(errors="ignore").strip()
            if raw:
                self.handle_line(raw, calibrate)
            if calibrate:
                continue
            self.tick()
            while not self.commands.empty():
                self.handle_command(self.commands.get())
