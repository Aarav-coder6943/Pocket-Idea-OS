#!/usr/bin/env python3
"""
Pocket Idea OS — server self-test (run BEFORE wiring the ESP32).

Usage (from the "pocket idea" folder, with the venv active):
    python server/test_server.py            # tests localhost:8000
    python server/test_server.py 192.168.1.5  # tests another host

Tests:
  1. GET  /health          (must return ok:true)
  2. POST /upload          (valid 1 s 16 kHz mono WAV  -> ok:true)
  3. POST /upload again    (same X-Request-ID          -> duplicate:true, no new idea)
  4. POST /upload          (garbage bytes              -> rejected with clear error)
  5. GET  /api/ideas       (uploaded idea present)
  6. PATCH + DELETE        (edit and remove the test idea)

Nothing here talks to the internet.
"""
import io
import math
import struct
import sys
import urllib.error
import urllib.request
import wave

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
BASE = f"http://{HOST}:8000"
REQ_ID = "selftest-0001"

PASS, FAIL = "\033[92mPASS\033[0m", "\033[91mFAIL\033[0m"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{PASS if ok else FAIL}] {name}" + (f" — {detail}" if detail else ""))


def make_wav(seconds=1.0, rate=16000) -> bytes:
    """1 s of 440 Hz tone at 16 kHz mono 16-bit (valid, non-empty audio)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(seconds * rate)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(n)
            )
        )
    return buf.getvalue()


def request(method, path, data=None, headers=None):
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return -1, str(e)


def main():
    print(f"Testing {BASE}\n")

    # 1. health
    code, body = request("GET", "/health")
    ok = code == 200 and '"ok":true' in body.replace(" ", "")
    check("GET /health", ok, f"HTTP {code}")
    if not ok:
        print("\nServer not responding — start it first:\n"
              "  .venv\\Scripts\\activate   (or activate.bat)\n"
              "  python -m uvicorn app:app --host 0.0.0.0 --port 8000 --app-dir server")
        sys.exit(1)

    # 2. valid upload
    wav = make_wav()
    code, body = request("POST", "/upload", data=wav, headers={
        "Content-Type": "audio/wav", "X-Request-ID": REQ_ID})
    ok = code == 200 and '"ok":true' in body.replace(" ", "")
    check("POST /upload (valid WAV)", ok, f"HTTP {code} {body[:120]}")

    # 3. duplicate
    code, body = request("POST", "/upload", data=wav, headers={
        "Content-Type": "audio/wav", "X-Request-ID": REQ_ID})
    ok = code == 200 and '"duplicate":true' in body.replace(" ", "")
    check("POST /upload (duplicate id -> deduped)", ok, f"HTTP {code} {body[:120]}")

    # 4. garbage rejected
    code, body = request("POST", "/upload", data=b"this is not audio at all" * 10,
                         headers={"Content-Type": "audio/wav"})
    ok = code in (400, 413) and '"ok":false' in body.replace(" ", "")
    check("POST /upload (garbage -> rejected)", ok, f"HTTP {code} {body[:120]}")

    # 5. list
    code, body = request("GET", "/api/ideas?filter=all")
    ok = code == 200 and REQ_ID in body or (code == 200 and '"ideas"' in body)
    check("GET /api/ideas", ok, f"HTTP {code}")

    # find the test idea id
    code, body = request("GET", "/api/ideas?filter=all")
    idea_id = None
    import json
    try:
        for it in json.loads(body)["ideas"]:
            if it.get("request_id") == REQ_ID:
                idea_id = it["id"]
                break
    except Exception:
        pass
    check("test idea found for edit/delete", idea_id is not None, f"id={idea_id}")

    if idea_id:
        code, body = request("PATCH", f"/api/ideas/{idea_id}",
                             data=json.dumps({"title": "Self-test idea",
                                              "tags": ["test"]}).encode(),
                             headers={"Content-Type": "application/json"})
        check("PATCH /api/ideas/{id}", code == 200, f"HTTP {code}")

        code, body = request("GET", f"/api/ideas/{idea_id}")
        ok = code == 200 and "Self-test idea" in body
        check("edit persisted", ok, f"HTTP {code}")

        code, body = request("DELETE", f"/api/ideas/{idea_id}")
        check("DELETE /api/ideas/{id}", code == 200, f"HTTP {code}")

        code, body = request("GET", f"/api/ideas/{idea_id}")
        check("delete persisted (now 404)", code == 404, f"HTTP {code}")

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
