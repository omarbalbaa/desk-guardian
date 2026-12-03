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
ESCALATE_EVERY = 5         # seconds between escalations while you're away
MAX_LEVEL = 5

PERSONAS = {
    "coach": "an intense, over-caffeinated productivity coach",
    "grandma": "a deeply disappointed grandmother who sighs a lot",
    "butler": "a passive-aggressive, impeccably polite English butler",
    "pirate": "a furious pirate captain whose crewmate abandoned his post",
    "drill": "a barking drill sergeant",
}

SYSTEM_TEMPLATE = """You are the voice of a desk guardian device that watches \
whether the user is at their desk. Your personality: {persona}.

You receive a JSON event describing what just happened. Reply with ONE or TWO \
short sentences (max 25 words), plain text only: no emojis, no quotation \
marks, no stage directions.

Escalation level runs 1-5: 1 is a mild nudge, 3 is properly annoyed, 5 is a \
full theatrical meltdown. Match the level. Never repeat or closely paraphrase \
anything in recent_lines. Use the numbers you're given (minutes away, breaks \
today) for specifics. Be funny, not cruel: tease the behavior, never the \
person's looks, health or identity.
If the event is "back", react to their return and how long they were gone.
If the event is "daily_summary", ignore the length limit and give a 3-4 \
sentence verdict on their discipline today."""

FALLBACKS = {
    "left": ["Hello? Your chair is empty.", "Where do you think you're going?"],
    "away": ["Still gone. I'm counting.", "This is not a short break anymore."],
    "back": ["Oh, you're back. How generous.", "Welcome back. Try staying this time."],
    "daily_summary": ["I'd say you did fine. I'm legally required to say that."],
}


class Guardian:
    def __init__(self, port, persona):
        self.ser = serial.Serial(port, 9600, timeout=0.1)
        time.sleep(2)  # Arduino resets when the port opens
        self.client = Groq()  # reads GROQ_API_KEY
        self.set_persona(persona)

        self.recent = []
        self.breaks_today = 0
        self.total_away = 0.0
        self.away_since = None
        self.last_escalation = 0.0
        self.level = 1
        self.break_until = None

        self.speech = queue.Queue()
        self.commands = queue.Queue()
        threading.Thread(target=self._speech_worker, daemon=True).start()
        threading.Thread(target=self._keyboard_worker, daemon=True).start()

    # ---- personality -----------------------------------------------------
    def set_persona(self, name):
        desc = PERSONAS.get(name, name)  # unknown names are used as free text
        self.system = SYSTEM_TEMPLATE.format(persona=desc)
        print(f"[persona] {desc}")

    # ---- LLM -------------------------------------------------------------
    def ask(self, event, **ctx):
        payload = {
            "event": event,
            "time": datetime.now().strftime("%H:%M"),
            "breaks_today": self.breaks_today,
            "recent_lines": self.recent[-5:],
            **ctx,
        }
        try:
            r = self.client.chat.completions.create(
                model=MODEL,
                max_tokens=250 if event == "daily_summary" else 100,
                messages=[
                    {"role": "system", "content": self.system},
                    {"role": "user", "content": json.dumps(payload)},
                ],
            )
            text = r.choices[0].message.content
            if not text:
                raise RuntimeError("Groq returned an empty message")
            text = text.strip()
        except Exception as e:  # network down, bad key, etc.
            print(f"[llm error] {e}")
            text = random.choice(FALLBACKS.get(event, FALLBACKS["away"]))
        self.recent.append(text)
        print(f"[guardian] {text}")
        self.speech.put(text)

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
            if engine:
                try:
                    engine.say(text)
                    engine.runAndWait()
                except Exception as e:
                    print(f"[tts error] {e}")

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
        print("Desk Guardian running. Type 'break 5', 'persona pirate', 'summary' or 'quit'.")
        while True:
            raw = self.ser.readline().decode(errors="ignore").strip()
            if raw:
                self.handle_line(raw, calibrate)
            if calibrate:
                continue
            self.tick()
            while not self.commands.empty():
                self.handle_command(self.commands.get())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", required=True, help="e.g. COM3 or /dev/ttyACM0")
    p.add_argument("--persona", default="coach", help=", ".join(PERSONAS))
    p.add_argument("--calibrate", action="store_true", help="only print distances")
    args = p.parse_args()

    g = Guardian(args.port, args.persona)
    try:
        g.run(args.calibrate)
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
