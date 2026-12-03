Desk Guardian - laptop side.

Listens to the Arduino over USB serial, asks Groq to write a fresh scolding
whenever you leave your desk (escalating the longer you're gone), and speaks
it out loud.

Setup:
    python -m venv .venv
    .\\.venv\\Scripts\\Activate.ps1             (Windows PowerShell)
    python -m pip install -r requirements.txt
    Add GROQ_API_KEY=... to the project .env file

Run:
    python guardian.py --port COM5             (Windows)
    python guardian.py --port /dev/ttyACM0     (Linux)
    python guardian.py --port /dev/cu.usbmodem1101   (macOS)
    python guardian.py --port COM5 --calibrate (just print distances)

Keyboard commands while running:
    break 5          pause guarding for 5 minutes
    persona pirate   switch personality (coach, grandma, butler, pirate, drill)
    summary          end-of-day verdict
    quit