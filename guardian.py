import argparse
import json
import os
import queue
import random
import sys
import threading
import time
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
ESCALATE_EVERY = 25        # seconds between escalations while you're away
MAX_LEVEL = 5
MAX_COMPLETION_TOKENS = 1024

PERSONAS = {
    "coach": "an intense, over-caffeinated productivity coach",
    "grandma": "a deeply disappointed grandmother who sighs a lot",
    "butler": "a passive-aggressive, impeccably polite English butler",
    "pirate": "a furious pirate captain whose crewmate abandoned his post",
    "drill": "a barking drill sergeant",
}

SYSTEM_TEMPLATE = """You are the user's desk companion, with the personality of \
{persona}. Talk like a real person who knows the user's workday, not an alert \
system. React specifically to what just happened and use the provided time, \
break count, minutes away, escalation level, and recent lines when relevant. \
Vary your phrasing and avoid repeating recent openings or catchphrases. Keep it \
warm and witty: tease the choice to wander, never the person's looks, health, \
or identity. Return only the spoken message, with no labels or stage directions. \
For "left", react to the first departure; for "away", make a fresh follow-up; \
for "back", welcome the user and acknowledge how long they were gone. For \
ordinary events, use one short natural sentence, preferably under 25 words. \
For "daily_summary", give a brief 3-sentence verdict on today's discipline."""

FALLBACKS = {
    "left": [
        "Your chair is still warm, and you've already vanished.",
        "I blinked and your seat was empty. Should I be worried?",
        "Off on a little adventure? I'll keep your spot for now.",
        "You slipped away before I could even finish that thought.",
        "The chair's empty again; at least give it a proper goodbye.",
        "I see you've gone walkabout. I'll keep an eye on the clock.",
    ],
    "away": [
        "You've been away {away_minutes:.1f} minutes; your desk is starting to miss you.",
        "Still away after {away_minutes:.1f} minutes. I hope the break is earning its keep.",
        "You've been gone {away_minutes:.1f} minutes; this break has ambition.",
        "That's {away_minutes:.1f} minutes away. Your to-do list is trying to get my attention.",
        "Still out after {away_minutes:.1f} minutes? I admire the commitment.",
        "It's been {away_minutes:.1f} minutes. Want me to start saving your tasks a seat?",
    ],
    "back": [
        "Back after {away_minutes:.1f} minutes? Good, the chair was getting lonely.",
        "There you are. I'll pretend that was a strategic break.",
        "Welcome back after {away_minutes:.1f} minutes; your desk saved your place.",
        "That was {away_minutes:.1f} minutes away. Ready to pick up where you left off?",
        "Welcome back. Your chair and I were just discussing your mysterious absence.",
        "You're back after {away_minutes:.1f} minutes. Let's make this next stretch count.",
    ],
    "daily_summary": [
        "You took {breaks_today} breaks and spent {total_minutes_away:.1f} minutes away. Tomorrow, let's make those exits a little more intentional.",
        "Today's tally: {breaks_today} breaks and {total_minutes_away:.1f} minutes away. Not bad, but I know you can be more deliberate.",
        "You stepped away {breaks_today} times for {total_minutes_away:.1f} minutes total. A little more focus tomorrow?",
        "{breaks_today} breaks and {total_minutes_away:.1f} minutes away today. Let's see if tomorrow feels more settled.",
        "You were away {total_minutes_away:.1f} minutes across {breaks_today} breaks. Not a bad day; let's build on it.",
        "Today's breaks: {breaks_today}, adding up to {total_minutes_away:.1f} minutes. You can make tomorrow even smoother.",
    ],
}


class Guardian:
    mode_name = "English GPT-OSS + local pyttsx3"

    def __init__(self, port, persona):
        self.ser = serial.Serial(port, 9600, timeout=0.1)
        time.sleep(2)  # Arduino resets when the port opens
        self.client = Groq()  # reads GROQ_API_KEY
        self.set_persona(persona)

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

    # ---- personality -----------------------------------------------------
    def set_persona(self, name):
        desc = PERSONAS.get(name, name)  # unknown names are used as free text
        self.persona_description = desc
        self.system = SYSTEM_TEMPLATE.format(persona=desc)
        print(f"[persona] {desc}")

    def build_payload(self, event, ctx):
        with self.recent_lock:
            recent_lines = self.recent[-5:]
        payload = {
            "event": event,
            "time": datetime.now().strftime("%H:%M"),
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
        templates = FALLBACKS.get(event, FALLBACKS["away"])
        values = {
            "away_minutes": payload.get("away_minutes", 0),
            "breaks_today": payload.get("breaks_today", self.breaks_today),
            "total_minutes_away": payload.get("total_minutes_away", 0),
        }
        candidates = [template.format(**values) for template in templates]
        recent = set(payload.get("recent_lines", []))
        unused = [text for text in candidates if text not in recent]
        return random.choice(unused or candidates)

    def publish_message(self, text, speak=True):
        with self.recent_lock:
            self.recent.append(text)
            del self.recent[:-20]
        print(f"[guardian] {text}")
        if speak:
            self.speech.put(text)

    # ---- LLM -------------------------------------------------------------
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
                text = self.generate_message(self.system, payload)
            except Exception as e:  # network down, bad key, empty response, etc.
                print(f"[llm error] {e}")
                text = self.fallback_message(event, payload)
            self.publish_message(text)
        finally:
            self.request_lock.release()

    def ask_async(self, event, **ctx):
        threading.Thread(target=self.ask, args=(event,), kwargs=ctx, daemon=True).start()

    # ---- speech ----------------------------------------------------------
    def _speech_worker(self):
        engine = None
        if pyttsx3:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 175)
            except Exception as e:
                print(f"[tts disabled] {e}")
        while True:
            text = self.speech.get()
            try:
                if text is None:
                    return
                if engine:
                    print("[tts] Playing queued message")
                    engine.say(text)
                    engine.runAndWait()
                    print("[tts] Playback finished")
                else:
                    print(f"[tts unavailable] Could not speak: {text}")
            except Exception as e:
                print(f"[tts error] {e}")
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

    # ---- keyboard --------------------------------------------------------
    def _keyboard_worker(self):
        for line in sys.stdin:
            self.commands.put(line.strip())

    def handle_command(self, cmd):
        parts = cmd.split(maxsplit=1)
        if not parts:
            return
        if parts[0] == "break":
            minutes = float(parts[1]) if len(parts) > 1 else 5
            self.break_until = time.time() + minutes * 60
            self.breaks_today += 1
            self.send("BREAK:1")
            print(f"[break] guarding paused for {minutes:g} min")
        elif parts[0] == "persona" and len(parts) > 1:
            self.set_persona(parts[1])
        elif parts[0] == "summary":
            self.ask_async(
                "daily_summary",
                total_minutes_away=round(self.total_away / 60, 1),
            )
        elif parts[0] == "quit":
            raise KeyboardInterrupt
        else:
            print("commands: break N | persona NAME | summary | quit")

    # ---- serial ----------------------------------------------------------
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
        elif line == "EVENT:BACK":
            if self.away_since:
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

        # End of a planned break.
        if self.break_until and now >= self.break_until:
            self.break_until = None
            self.send("BREAK:0")
            print("[break] over, guarding resumed")

        # Escalate while away.
        if self.away_since and now - self.last_escalation >= ESCALATE_EVERY:
            self.last_escalation = now
            self.level = min(MAX_LEVEL, self.level + 1)
            self.send(f"LEVEL:{self.level}")
            self.ask_async(
                "away",
                level=self.level,
                away_minutes=round((now - self.away_since) / 60, 1),
            )

    def run(self, calibrate=False):
        print(
            f"Desk Guardian ({self.mode_name}) running. "
            "Type 'break 5', 'persona pirate', 'summary' or 'quit'."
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


def build_parser():
    p = argparse.ArgumentParser()
    p.add_argument("--port", required=True, help="e.g. COM3 or /dev/ttyACM0")
    p.add_argument("--persona", default="coach", help=", ".join(PERSONAS))
    p.add_argument("--calibrate", action="store_true", help="only print distances")
    return p


def main():
    args = build_parser().parse_args()

    g = Guardian(args.port, args.persona)
    try:
        g.run(args.calibrate)
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        g.shutdown()


if __name__ == "__main__":
    main()
