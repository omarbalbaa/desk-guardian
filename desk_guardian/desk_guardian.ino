/*
  Desk Guardian - Arduino side
  Watches your chair with an ultrasonic sensor. When you leave, it blinks and
  beeps, and tells the laptop (over USB serial) so an LLM can shout at you.

  Wiring:
    HC-SR04  VCC->5V  GND->GND  Trig->D9  Echo->D10
    Buzzer   +->D8    -  ->GND
    Green LED  D3 -> 220R -> LED -> GND
    Yellow LED D4 -> 220R -> LED -> GND
    Red LED    D5 -> 220R -> LED -> GND

  Serial protocol (9600 baud, one message per line)
    Arduino -> PC:  EVENT:GRACE | EVENT:LEFT | EVENT:BACK | DIST:<cm>
    PC -> Arduino:  LEVEL:<1-5>  (alarm intensity)
                    BREAK:1 / BREAK:0  (pause / resume guarding)
*/

const uint8_t TRIG = 9, ECHO = 10, BUZZER = 8;
const uint8_t LED_G = 3, LED_Y = 4, LED_R = 5;

// Calibrate: run `python guardian.py --calibrate`, sit at your desk, read the
// distance, then set this to about 20 cm above it.
const int THRESHOLD_CM = 60;

const unsigned long SAMPLE_MS = 150;          // how often we measure
const unsigned long GRACE_MS = 5000;          // brief movements don't count
const unsigned long RETURN_CONFIRM_MS = 1000; // must be back this long

enum State { PRESENT, GRACE, AWAY };
State state = PRESENT;
bool breakMode = false;
int level = 1;

unsigned long lastSample = 0, lastDistPrint = 0, lastBlink = 0;
unsigned long farSince = 0, nearSince = 0;
bool blinkOn = false;
long lastDistance = 0;

long readOnce() {
  digitalWrite(TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG, LOW);
  unsigned long d = pulseIn(ECHO, HIGH, 25000); // ~4 m max
  if (d == 0) return 999;                       // no echo = nothing close
  return d / 58;
}

// Median of 3 readings to ignore random glitches.
long readCm() {
  long a = readOnce(); delay(5);
  long b = readOnce(); delay(5);
  long c = readOnce();
  if (a > b) { long t = a; a = b; b = t; }
  if (b > c) { long t = b; b = c; c = t; }
  if (a > b) { long t = a; a = b; b = t; }
  return b;
}

void setLeds(bool g, bool y, bool r) {
  digitalWrite(LED_G, g);
  digitalWrite(LED_Y, y);
  digitalWrite(LED_R, r);
}

void handleSerial() {
  static String buf = "";
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n') {
      buf.trim();
      if (buf.startsWith("LEVEL:")) {
        level = constrain(buf.substring(6).toInt(), 1, 5);
      } else if (buf == "BREAK:1") {
        breakMode = true;
        noTone(BUZZER);
      } else if (buf == "BREAK:0") {
        breakMode = false;
        state = PRESENT; // re-evaluate from scratch
        nearSince = 0;
      }
      buf = "";
    } else if (ch != '\r') {
      buf += ch;
    }
  }
}

void updateMeasurement(unsigned long now) {
  lastDistance = readCm();
  bool far = lastDistance >= THRESHOLD_CM;

  switch (state) {
    case PRESENT:
      if (far) {
        state = GRACE;
        farSince = now;
        Serial.println("EVENT:GRACE");
      }
      break;

    case GRACE:
      if (!far) {
        state = PRESENT;
      } else if (now - farSince >= GRACE_MS) {
        state = AWAY;
        level = 1;
        nearSince = 0;
        Serial.println("EVENT:LEFT");
      }
      break;

    case AWAY:
      if (!far) {
        if (nearSince == 0) nearSince = now;
        if (now - nearSince >= RETURN_CONFIRM_MS) {
          state = PRESENT;
          nearSince = 0;
          noTone(BUZZER);
          Serial.println("EVENT:BACK");
        }
      } else {
        nearSince = 0;
      }
      break;
  }
}

void updateOutputs(unsigned long now) {
  if (breakMode) {
    setLeds(false, true, false); // steady yellow = on a break
    return;
  }

  switch (state) {
    case PRESENT:
      setLeds(true, false, false);
      break;

    case GRACE:
      setLeds(false, true, false);
      break;

    case AWAY: {
      // Higher level = faster blinking, higher pitch.
      unsigned long interval = max(120, 700 - level * 120);
      if (now - lastBlink >= interval) {
        lastBlink = now;
        blinkOn = !blinkOn;
        setLeds(false, false, blinkOn);
        if (blinkOn) tone(BUZZER, 500 + level * 250, interval / 2);
      }
      break;
    }
  }
}

void setup() {
  pinMode(TRIG, OUTPUT);
  pinMode(ECHO, INPUT);
  pinMode(BUZZER, OUTPUT);
  pinMode(LED_G, OUTPUT);
  pinMode(LED_Y, OUTPUT);
  pinMode(LED_R, OUTPUT);
  Serial.begin(9600);

  // Startup chirp so you know it's alive.
  setLeds(true, true, true);
  tone(BUZZER, 1000, 120);
  delay(250);
  setLeds(false, false, false);
}

void loop() {
  unsigned long now = millis();

  handleSerial();

  if (!breakMode && now - lastSample >= SAMPLE_MS) {
    lastSample = now;
    updateMeasurement(now);
  }

  // Stream the distance once a second (used for calibration).
  if (now - lastDistPrint >= 1000) {
    lastDistPrint = now;
    Serial.print("DIST:");
    Serial.println(lastDistance);
  }

  updateOutputs(now);
}
