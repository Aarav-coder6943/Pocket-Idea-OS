# ============================================================================
# Pocket Idea OS — server configuration (single source of truth)
# Override any value with an environment variable of the same name.
# ============================================================================
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent          # .../pocket idea/server
DATA_DIR = Path(os.environ.get("POCKET_DATA_DIR", BASE_DIR.parent / "data"))
RECORDINGS_DIR = DATA_DIR / "recordings"            # raw WAVs (kept for retry/debug)
DB_PATH = DATA_DIR / "ideas.db"                     # SQLite database

# --- Network: bind to LAN only (0.0.0.0 = reachable from phone too) ---
HOST = os.environ.get("POCKET_HOST", "0.0.0.0")
PORT = int(os.environ.get("POCKET_PORT", "8000"))

# --- Upload validation ---
MAX_UPLOAD_BYTES = 2 * 1024 * 1024   # 2 MB hard cap (5 s @16 kHz mono ≈ 160 KB)
MAX_AUDIO_SECONDS = 60               # reject longer audio
ALLOWED_RATES = {8000, 16000, 22050, 24000, 32000, 44100, 48000}
ALLOWED_BITS = {8, 16}
ALLOWED_CHANNELS = {1, 2}

# --- Speech-to-text (offline; no internet needed after model download) ---
# "base" = good speed/accuracy balance on your RTX 4050 / CPU fallback.
# Options: "tiny", "base", "small" (bigger = slower + more accurate).
WHISPER_MODEL = os.environ.get("POCKET_WHISPER_MODEL", "base")
WHISPER_DEVICE = os.environ.get("POCKET_WHISPER_DEVICE", "auto")   # auto|cuda|cpu
WHISPER_COMPUTE = os.environ.get("POCKET_WHISPER_COMPUTE", "")     # "" = pick by device

# --- Title rule (V1: simple excerpt, transcript stored unchanged) ---
TITLE_MAX_CHARS = 60
TITLE_MAX_WORDS = 10

# --- Logging ---
# Transcripts and audio contents are NEVER written to the log.
LOG_LEVEL = os.environ.get("POCKET_LOG_LEVEL", "INFO")
