# Pocket Idea OS — V1

Hold the touch sensor → speak → release. Audio uploads over Wi-Fi to your
laptop, transcribes **locally** (offline Whisper), and appears in a dark,
responsive planner on laptop + phone.

**No cloud. No internet needed after install. No LLM. No soldering.**

---

## Folder structure

```
pocket idea/
├── README.md
├── .gitignore
├── firmware/
│   └── pocket_idea_os/
│       ├── pocket_idea_os.ino          ← ESP32-C3 firmware (all states)
│       ├── config.h                    ← ALL pins/timings (single config)
│       ├── wifi_credentials.h          ← YOUR Wi-Fi + laptop IP (never commit)
│       └── wifi_credentials.example.h  ← template
└── server/
    ├── requirements.txt                ← pinned Python deps
    ├── config.py                       ← ALL server settings (single config)
    ├── app.py                          ← FastAPI app (upload + API + static)
    ├── database.py                     ← SQLite layer
    ├── transcriber.py                  ← faster-whisper, GPU→CPU fallback
    ├── test_server.py                  ← self-test you run in Stage 3
    └── static/
        ├── index.html                  ← planner UI
        ├── style.css                   ← dark theme
        └── app.js                      ← cards/search/edit/delete
data/                                   ← created at runtime
    ├── ideas.db                        ← SQLite database
    └── recordings/                     ← uploaded WAVs
```

**Configuration lives in exactly two files:** `config.h` (device) and
`server/config.py` (laptop). Credentials live only in `wifi_credentials.h`
(gitignored).

---

## Wiring (final)

```
ESP32-C3 Super Mini        Module
─────────────────────      ─────────────────
3V3   ──┬───────────────   OLED VCC      ← 3V3 ONLY (never 5V)
        └───────────────   Touch VCC     ← 3V3 ONLY (never 5V)
        └───────────────   Mic VDD       ← 3V3 ONLY (never 5V)
GND   ──┬───────────────   OLED GND
        ├───────────────   Touch GND
        ├───────────────   Mic GND
        └───────────────   Mic L/R       ← tie L/R to GND (left channel)
GPIO4 ─────────────────    OLED SDA
GPIO5 ─────────────────    OLED SCK (SCL)
GPIO1 ─────────────────    Touch I/O
GPIO6 ─────────────────    Mic SCK (BCLK)
GPIO7 ─────────────────    Mic WS  (LRCLK)
GPIO3 ─────────────────    Mic SD  (data out from mic)

Never wire: GPIO2/8/9 (boot straps), GPIO18/19 (USB), GPIO20/21 (serial)
Power: USB only. Do NOT connect external power while USB is attached.
```

---

## Wiring diagram

```mermaid
graph LR
    M["I2S microphone<br/>BCLK GPIO 6 / WS GPIO 7 / SD GPIO 3"] --> C["ESP32-C3 Super Mini<br/>Pocket Idea OS V1"]
    T["Touch sensor<br/>GPIO 1"] --> C
    C --> O["OLED<br/>SDA GPIO 4 / SCK GPIO 5"]
    C <-->|"Wi-Fi (device joins laptop network)"| S["Laptop server"]
    C -. "own access point" .-> P["Phone browser<br/>review & playback"]
```

## Install — laptop (once)

Open **PowerShell**:

```powershell
# 1. Python 3.10–3.12 (3.11 recommended). Check first:
python --version
# If missing or <3.10:  winget install Python.Python.3.11

# 2. Create virtual environment in the project folder
cd "C:\Users\Aarav Arora\Desktop\AI_Experiments\pocket idea"
python -m venv .venv

# 3. Activate it (every new terminal before running the server)
.\.venv\Scripts\Activate.ps1
# If blocked by policy:  Set-ExecutionPolicy -Scope Process RemoteSigned

# 4. Install pinned dependencies
pip install -r server\requirements.txt
```

First server start downloads the Whisper `base` model (~150 MB) — that is the
**only** time internet is needed. Afterwards it runs fully offline.

GPU (optional, auto-fallback to CPU if it fails):
```powershell
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12==9.*
```
The server logs which device it chose. CPU-only works fine for ≤5 s clips.

---

## Run — laptop

**Easiest (recommended):**
```powershell
cd "C:\Users\Aarav Arora\Desktop\AI_Experiments\pocket idea"
powershell -ExecutionPolicy Bypass -File .\start_server.ps1
```
This adds the pip-installed NVIDIA DLLs to PATH (GPU transcription) and
binds `0.0.0.0:8000` (laptop + phone reachable). If GPU libs are missing it
prints a notice and runs CPU-only — either way it works.

**Manual equivalent:**
```powershell
cd "C:\Users\Aarav Arora\Desktop\AI_Experiments\pocket idea"
.\.venv\Scripts\Activate.ps1
python -m uvicorn app:app --host 0.0.0.0 --port 8000 --app-dir server
```
(Manual mode = CPU-only unless you also add the nvidia bin dirs to PATH —
the script does that for you.)

Expected log lines:
```
[INFO] Data dir : ...pocket idea\data
[INFO] Whisper  : 'base' loading in background (GPU preferred, CPU fallback)
[INFO] Planner  : http://<this-machine-ip>:8000/
```
First start also prints `Loading whisper 'base' ...` then `ready`.

**Stop:** `Ctrl+C` in that terminal. **Restart:** same command.

### Find your laptop's local IP (needed by the device)

```powershell
ipconfig | Select-String "IPv4"
# e.g. 192.168.1.42
```
Put that IP in `firmware/pocket_idea_os/wifi_credentials.h` as `SERVER_HOST`.

### Windows Firewall (once)

First run prompts "Allow Python to access networks?" → check **both**
network types → **Allow access**. If you clicked Cancel previously:

```powershell
# Run in an ADMIN PowerShell (right-click Start → "Terminal (Admin)"):
New-NetFirewallRule -DisplayName "Pocket Idea OS" -Direction Inbound `
  -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```
(Non-admin shells get `Access is denied` — that's expected; admin is required.)
Remove later with: `Remove-NetFirewallRule -DisplayName "Pocket Idea OS"`
(Private = home network only. Do **not** add router port forwarding — the
server is LAN-only by design.)

---

## Install — firmware (once)

1. Arduino IDE → **File → Preferences → Additional Boards Manager URL:**
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
2. **Boards Manager** → install **esp32 by Espressif Systems** (3.1.1)
3. **Library Manager** → install **Adafruit SSD1306** (2.5.13) and
   **Adafruit GFX Library** (1.11.11)
   (`ESP_I2S` ships with the board core — no install needed.)
4. Edit `firmware/pocket_idea_os/wifi_credentials.h`:
   your Wi-Fi name, password, laptop IP, port `8000`.
5. **Tools → Board → esp32 → ESP3C3 Dev Module**
6. **Tools → Port** → your `COMx`
7. Open `firmware/pocket_idea_os/pocket_idea_os.ino` → **Upload (→)**
   (If "Connecting..." hangs: hold BOOT, click Upload, release BOOT.)
8. **Tools → Serial Monitor → 115200**

Expected boot log:
```
[Pocket Idea OS] V1 full firmware
  Free heap at boot: 268304 bytes
[WIFI] OK, IP=192.168.1.42, heap=199536
[AUDIO] buffer 160044 bytes, max record 5 s, heap now 39444
[STATE] READY
```

---

## Test — stage 3 (server alone, before ESP32 upload)

```powershell
# terminal 1: server running (see Run above)
# terminal 2:
cd "C:\Users\Aarav Arora\Desktop\AI_Experiments\pocket idea"
.\.venv\Scripts\Activate.ps1
python server\test_server.py
```
Expected: all checks `PASS` (health, valid upload, dedupe, rejection,
list, edit, delete). Test ideas are cleaned up automatically.

Optional — full transcription pipeline test (uses a Windows-TTS speech file
at `%TEMP%\pocket_test_speech.wav`; recreates it automatically if missing):
```powershell
python server\test_speech_e2e.py
# E2E SPEECH TEST: PASS  -> upload + STT + title rule + delete all verified
```

Then open the planner: `http://<your-laptop-ip>:8000/` (and from your
phone on the same Wi-Fi).

---

## State machine (device)

| State | OLED | Trigger |
|---|---|---|
| READY | `READY` | boot / after SAVED or ERR |
| RECORDING | `REC` + seconds | touch pressed (debounced 50 ms) |
| SENDING | `SENDING` | touch released (or buffer full at 5 s) |
| SAVED | `SAVED` 1.5 s | server ACK JSON `{"ok":true}` received |
| ERROR | `ERR` + reason 3 s | see table below |

**Error handling:**

| OLED | Cause | Behavior |
|---|---|---|
| `TOO SHORT` | held < 300 ms | nothing uploaded, back to READY |
| `NO MIC DATA` | I2S silent 1 s | wiring fault, recording discarded |
| `I2S INIT FAIL` | driver start failed | boot/wiring issue |
| `NOT SAVED — WILL RETRY` | 3 failed uploads | WAV kept in RAM, auto-retry every 15 s ×5 |
| `SERVER REJECTED` | HTTP 4xx | not retried (bad request), see server log |
| Wi-Fi down | reconnect attempt | 15 s timeout, then retries above |

- **Duplicates:** each capture sends `X-Request-ID`; server dedupes on it —
  a re-sent upload can never create two ideas.
- **Touch during SENDING is ignored** → no double submissions.
- **Tap < 150 ms** ignored (debounce + minimum-touch check).
- If a retained-but-unsent capture is replaced by a new press, the serial
  log prints `pending unsent capture discarded` (it had already shown
  `NOT SAVED` and retried 5×).
- **Transcript failure ≠ lost idea:** audio is saved to disk *before*
  transcription. The card shows "Transcribing…" + a `↻ STT` retry button.

---

## End-to-end test checklist (Stage 7)

1. Short idea (<5 s): READY → REC → SENDING → SAVED → card appears transcribed.
2. Long hold: stops at 5 s (max), uploads anyway.
3. Quick tap: `TOO SHORT`, no idea created.
4. Phone: planner loads at `http://<laptop-ip>:8000/`.
5. Kill server → capture → `NOT SAVED — WILL RETRY` → restart server →
   `SAVED` appears within ~75 s (auto-retry), idea shows up once.
6. Kill Wi-Fi → capture → same retry path (ERROR shown, then reconnects).
7. Speak nothing (hold 2 s in silence) → card with "No speech detected".
8. Edit title + transcript, reload page → changes persist (SQLite).
9. Search, filter Unprocessed/Archived, archive, unarchive, delete-with-confirm.
10. Restart server → all ideas still present (`data/ideas.db`).
11. Two rapid taps → only one idea (dedupe + debounce).

---

## Debugging

- **Always capture the exact output:** Arduino Serial Monitor (115200) or
  the uvicorn terminal. Paste errors verbatim when asking for help.
- Upload failing: check serial `[UPLOAD] HTTP <code>` — `404/413/400` are
  server-side (read server log), `-1`/`5xx` = retry path, no response =
  wrong IP / firewall / different Wi-Fi network (both devices must be on
  the same network).
- OLED blank: serial prints `[ERROR] SSD1306 not found` → wiring/address.
- Recording flat/zero: mic `L/R` must be grounded; check `NO MIC DATA`.
- Server starts but phone can't connect: firewall rule above + confirm both
  devices on the same SSID (not "guest network").
- Model won't load: `pip show faster-whisper` (1.2.1). GPU errors →
  read the warning; CPU fallback engages automatically.

## Uninstall / clean

```powershell
Remove-Item -Recurse .venv, data, server\__pycache__
```
Your ideas live in `data/ideas.db` — back that file up to keep them.

## Security notes (V1 scope)

- Server binds `0.0.0.0:8000` **on your LAN only** — no port forwarding,
  no HTTPS (home LAN trust model), no auth. Do not expose to the internet.
- 2 MB upload cap, WAV validated (rate/channels/depth/duration) before save.
- Dedupe via `X-Request-ID` prevents double-click/retry duplicates.
- Wi-Fi credentials only in `wifi_credentials.h` (gitignored).
- Logs never contain transcript text or audio — only sizes, ids, timings.

---

**About the author:** I'm Aarav, a 15-year-old developer, and this project is one of my self-taught experiments. Found a bug or have an idea? Open an issue — I'd love to hear it.