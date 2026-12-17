"""One-shot E2E test: real speech WAV -> /upload -> transcription check.
Deletes the test idea afterwards. Offline (Windows TTS file, no internet)."""
import audioop
import io
import json
import sys
import time
import urllib.request
import wave
from pathlib import Path

SRC = Path.home() / "AppData/Local/Temp/pocket_test_speech.wav"
BASE = "http://127.0.0.1:8000"
EXPECTED = "quick brown fox"


def ensure_speech_file() -> None:
    """Generate the sample offline with Windows built-in TTS if missing."""
    if SRC.exists():
        return
    print(f"generating {SRC} via Windows TTS ...")
    import subprocess
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SetOutputToWaveFile('{SRC}'); "
        '$s.Speak("The quick brown fox jumps over the lazy dog. '
        'Remember to buy groceries tomorrow."); $s.Dispose()'
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    if not SRC.exists():
        raise SystemExit(f"TTS generation failed: {SRC} not created")

h = json.load(urllib.request.urlopen(f"{BASE}/health", timeout=10))
print(f"health ok={h['ok']} model={h['model']['state']} device={h['model']['device']}")
if h["model"]["state"] == "error":
    print("model failed to load:", h["model"]["error"])
    sys.exit(1)

ensure_speech_file()

# Convert the TTS recording to the device's format: 16 kHz mono 16-bit WAV.
src = wave.open(str(SRC), "rb")
print(f"source wav: rate={src.getframerate()} ch={src.getnchannels()} bits={src.getsampwidth()*8}")
raw = src.readframes(src.getnframes())
if src.getnchannels() == 2:
    raw = audioop.tomono(raw, 2, 0.5, 0.5)
raw, _ = audioop.ratecv(raw, 2, 1, src.getframerate(), 16000, None)
src.close()
out = io.BytesIO()
w = wave.open(out, "wb")
w.setnchannels(1)
w.setsampwidth(2)
w.setframerate(16000)
w.writeframes(raw)
w.close()
data = out.getvalue()
print(f"device-format wav: {len(data)} bytes ({len(data)/32000:.1f}s)")

req = urllib.request.Request(
    f"{BASE}/upload", data=data, method="POST",
    headers={"Content-Type": "audio/wav", "X-Request-ID": "speech-e2e-0001"},
)
t0 = time.time()
resp = json.load(urllib.request.urlopen(req, timeout=180))
print(f"upload response ({time.time()-t0:.1f}s): {json.dumps(resp)}")

idea = json.load(urllib.request.urlopen(f"{BASE}/api/ideas/{resp['idea_id']}", timeout=10))["idea"]
print("TITLE      :", idea["title"])
print("TRANSCRIPT :", (idea["transcript"] or "(none)")[:300])

match = EXPECTED in (idea["transcript"] or "").lower()

# cleanup test idea + audio
urllib.request.urlopen(urllib.request.Request(
    f"{BASE}/api/ideas/{resp['idea_id']}", method="DELETE"), timeout=10)
print("\ncleaned up test idea")

print(f"E2E SPEECH TEST: {'PASS' if match else 'FAIL'} (expected: '{EXPECTED}')")
sys.exit(0 if match else 1)
