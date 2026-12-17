# ============================================================================
# Pocket Idea OS — FastAPI server
# Endpoints:
#   GET  /health              -> liveness + model status + counts
#   POST /upload              -> receive WAV from ESP32 (bounded, deduped, ACK'd)
#   GET  /api/ideas           -> list/search/filter ideas
#   GET  /api/ideas/{id}      -> one idea
#   PATCH /api/ideas/{id}     -> edit title/transcript/tags/status/processed
#   DELETE /api/ideas/{id}    -> delete idea + its audio file
#   GET  /api/transcribe      -> re-run STT on an idea's audio (retry failures)
#   GET  /                    -> planner web app (static files)
# Runs LAN-only; no internet required after model download.
# ============================================================================
import io
import logging
import re
import time
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import config
import database
import transcriber

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("pocket")


# ---------------------------------------------------------------- lifecycle
@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init()
    transcriber.start_loading()
    log.info("Data dir : %s", config.DATA_DIR)
    log.info("DB       : %s", config.DB_PATH)
    log.info("Upload cap: %d bytes, max %d s", config.MAX_UPLOAD_BYTES, config.MAX_AUDIO_SECONDS)
    log.info("Whisper  : '%s' loading in background (GPU preferred, CPU fallback)", config.WHISPER_MODEL)
    log.info("Planner  : http://<this-machine-ip>:%d/  (LAN only)", config.PORT)
    yield


app = FastAPI(title="Pocket Idea OS", version="1.0", lifespan=lifespan)


# ---------------------------------------------------------------- health
@app.get("/health")
def health() -> dict:
    return {
        "ok": True,
        "service": "pocket-idea-os",
        "model": transcriber.status(),
        "ideas": database.counts(),
        "time": time.time(),
    }


# ---------------------------------------------------------------- WAV checks
class WavInfo:
    def __init__(self, rate: int, channels: int, bits: int, seconds: float, frames: int):
        self.rate, self.channels, self.bits = rate, channels, bits
        self.seconds, self.frames = seconds, frames


def parse_wav(data: bytes) -> WavInfo:
    """Validate a PCM WAV using stdlib wave. Raises ValueError with a clear reason."""
    if len(data) < 44:
        raise ValueError("file too small to be a WAV")
    if data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, bits, rate, frames = (
                w.getnchannels(), w.getsampwidth() * 8, w.getframerate(), w.getnframes(),
            )
    except wave.Error as e:
        raise ValueError(f"invalid WAV: {e}")
    if channels not in config.ALLOWED_CHANNELS:
        raise ValueError(f"unsupported channel count {channels}")
    if bits not in config.ALLOWED_BITS:
        raise ValueError(f"unsupported bit depth {bits}")
    if rate not in config.ALLOWED_RATES:
        raise ValueError(f"unsupported sample rate {rate}")
    seconds = frames / rate if rate else 0
    if seconds <= 0:
        raise ValueError("empty recording (0 audio frames)")
    if seconds > config.MAX_AUDIO_SECONDS:
        raise ValueError(f"audio too long ({seconds:.1f}s > {config.MAX_AUDIO_SECONDS}s)")
    return WavInfo(rate, channels, bits, seconds, frames)


def derive_title(transcript: str) -> str:
    """V1 rule: first few words of the transcript, trimmed to a sane length."""
    words = transcript.strip().split()
    if not words:
        return "Untitled idea"
    title = " ".join(words[: config.TITLE_MAX_WORDS])
    if len(title) > config.TITLE_MAX_CHARS:
        title = title[: config.TITLE_MAX_CHARS].rstrip() + "…"
    return title


def safe_request_id(raw: Optional[str]) -> Optional[str]:
    """Device-generated dedupe key: keep only safe chars, cap length."""
    if not raw:
        return None
    rid = re.sub(r"[^A-Za-z0-9._-]", "", raw)[:64]
    return rid or None


# ---------------------------------------------------------------- upload
@app.post("/upload")
async def upload(request: Request) -> JSONResponse:
    t0 = time.perf_counter()

    # --- size limit (reject BEFORE reading the whole body when possible) ---
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > config.MAX_UPLOAD_BYTES:
        log.warning("upload rejected: declared size %s over cap", declared)
        raise HTTPException(status_code=413, detail={
            "ok": False, "error": f"upload exceeds {config.MAX_UPLOAD_BYTES} bytes"})

    body = await request.body()
    if len(body) > config.MAX_UPLOAD_BYTES:
        log.warning("upload rejected: actual size %d over cap", len(body))
        raise HTTPException(status_code=413, detail={
            "ok": False, "error": f"upload exceeds {config.MAX_UPLOAD_BYTES} bytes"})
    if not body:
        raise HTTPException(status_code=400, detail={"ok": False, "error": "empty body"})

    request_id = safe_request_id(request.headers.get("x-request-id"))

    # --- duplicate protection: same device capture arriving twice ---
    if request_id:
        existing = database.find_by_request_id(request_id)
        if existing:
            log.info("upload deduped: request_id=%s idea=%d", request_id, existing["id"])
            return JSONResponse({"ok": True, "duplicate": True, "idea_id": existing["id"]})

    # --- validate audio ---
    try:
        info = parse_wav(body)
    except ValueError as e:
        log.warning("upload rejected: %s", e)
        raise HTTPException(status_code=400, detail={"ok": False, "error": str(e)})

    # --- store file first: an ACKed upload is never lost ---
    name = request_id or f"rec-{int(time.time()*1000)}"
    wav_path = config.RECORDINGS_DIR / f"{name}.wav"
    wav_path.write_bytes(body)

    idea = database.create_idea(
        request_id=request_id,
        title=f"Recording {time.strftime('%Y-%m-%d %H:%M')}",   # replaced after STT
        transcript="",
        audio_file=str(wav_path.relative_to(config.DATA_DIR)),
        duration_ms=int(info.seconds * 1000),
        source="device",
        processed=False,
    )
    log.info(
        "upload ok: idea=%d bytes=%d rate=%d ch=%d %.2fs req=%s %.0fms",
        idea["id"], len(body), info.rate, info.channels, info.seconds,
        request_id or "-", (time.perf_counter() - t0) * 1000,
    )

    # --- transcribe synchronously: device shows SAVED only after the idea exists.
    #     (audio file is already on disk either way — nothing is lost on failure.)
    transcript, language, error = transcriber.transcribe(wav_path)
    if error == "empty":
        # Transcription ran and found only silence: mark processed so the UI
        # shows "No speech detected" instead of an endless "Transcribing…".
        database.update_idea(idea["id"], {"processed": True})
        log.info("transcribe: idea=%d no speech detected", idea["id"])
    elif transcript:
        database.update_idea(idea["id"], {
            "transcript": transcript,
            "title": derive_title(transcript),
            "processed": True,
        })
        log.info("transcribe: idea=%d ok lang=%s chars=%d %.0fms",
                 idea["id"], language, len(transcript), (time.perf_counter() - t0) * 1000)
    else:
        log.error("transcribe failed: idea=%d error=%s", idea["id"], error)

    idea = database.get_idea(idea["id"])
    return JSONResponse({
        "ok": True,
        "duplicate": False,
        "idea_id": idea["id"],
        "transcribed": bool(idea["processed"]),
        "transcribe_error": error if (error not in (None, "empty")) else None,
    })


# ---------------------------------------------------------------- ideas API
@app.get("/api/ideas")
def api_list_ideas(
    q: str = Query("", description="search title/transcript/tags"),
    status: str = Query("", pattern="^(|active|archived)$"),
    filter: str = Query("all", pattern="^(all|unprocessed|archived)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    processed: Optional[bool] = None
    st = status
    if filter == "unprocessed":
        processed = False
        st = st or "active"
    elif filter == "archived":
        st = "archived"
    ideas = database.list_ideas(search=q, status=st, processed=processed,
                                limit=limit, offset=offset)
    return {"ok": True, "ideas": ideas, "counts": database.counts()}


@app.get("/api/ideas/{idea_id}")
def api_get_idea(idea_id: int) -> dict:
    idea = database.get_idea(idea_id)
    if not idea:
        raise HTTPException(404, {"ok": False, "error": "idea not found"})
    return {"ok": True, "idea": idea}


@app.patch("/api/ideas/{idea_id}")
async def api_update_idea(idea_id: int, request: Request) -> dict:
    if not database.get_idea(idea_id):
        raise HTTPException(404, {"ok": False, "error": "idea not found"})
    try:
        fields = await request.json()
    except Exception:
        raise HTTPException(400, {"ok": False, "error": "invalid JSON body"})
    if not isinstance(fields, dict):
        raise HTTPException(400, {"ok": False, "error": "body must be an object"})
    # field validation
    if "title" in fields and (not isinstance(fields["title"], str) or len(fields["title"]) > 200):
        raise HTTPException(422, {"ok": False, "error": "title must be a string <=200 chars"})
    if "transcript" in fields and (not isinstance(fields["transcript"], str) or len(fields["transcript"]) > 20000):
        raise HTTPException(422, {"ok": False, "error": "transcript must be a string <=20000 chars"})
    if "tags" in fields:
        if (not isinstance(fields["tags"], list)
                or any(not isinstance(t, str) or len(t) > 40 for t in fields["tags"])
                or len(fields["tags"]) > 10):
            raise HTTPException(422, {"ok": False, "error": "tags must be <=10 strings of <=40 chars"})
    if "status" in fields and fields["status"] not in ("active", "archived"):
        raise HTTPException(422, {"ok": False, "error": "status must be active|archived"})
    if "processed" in fields and not isinstance(fields["processed"], bool):
        raise HTTPException(422, {"ok": False, "error": "processed must be boolean"})
    idea = database.update_idea(idea_id, fields)
    log.info("idea %d updated fields=%s", idea_id, sorted(fields.keys()))
    return {"ok": True, "idea": idea}


@app.delete("/api/ideas/{idea_id}")
def api_delete_idea(idea_id: int) -> dict:
    idea = database.get_idea(idea_id)
    if not idea:
        raise HTTPException(404, {"ok": False, "error": "idea not found"})
    if idea.get("audio_file"):
        audio = config.DATA_DIR / idea["audio_file"]
        try:
            audio.unlink(missing_ok=True)
        except OSError as e:
            log.warning("could not delete audio %s: %s", audio, e)
    database.delete_idea(idea_id)
    log.info("idea %d deleted (audio removed=%s)", idea_id, bool(idea.get("audio_file")))
    return {"ok": True}


@app.post("/api/ideas/{idea_id}/transcribe")
def api_retranscribe(idea_id: int) -> dict:
    """Retry transcription for an idea whose STT failed."""
    idea = database.get_idea(idea_id)
    if not idea:
        raise HTTPException(404, {"ok": False, "error": "idea not found"})
    if not idea.get("audio_file"):
        raise HTTPException(422, {"ok": False, "error": "no audio stored for this idea"})
    wav_path = config.DATA_DIR / idea["audio_file"]
    if not wav_path.exists():
        raise HTTPException(422, {"ok": False, "error": "audio file missing on disk"})
    transcript, language, error = transcriber.transcribe(wav_path)
    if transcript:
        database.update_idea(idea_id, {
            "transcript": transcript, "title": derive_title(transcript), "processed": True,
        })
        log.info("retranscribe: idea=%d ok chars=%d", idea_id, len(transcript))
        return {"ok": True, "idea": database.get_idea(idea_id)}
    log.error("retranscribe: idea=%d failed error=%s", idea_id, error)
    raise HTTPException(500, {"ok": False, "error": error or "transcription failed"})


# ---------------------------------------------------------------- audio playback
@app.get("/api/ideas/{idea_id}/audio")
def api_idea_audio(idea_id: int):
    idea = database.get_idea(idea_id)
    if not idea or not idea.get("audio_file"):
        raise HTTPException(404, {"ok": False, "error": "no audio"})
    path = config.DATA_DIR / idea["audio_file"]
    if not path.exists():
        raise HTTPException(404, {"ok": False, "error": "audio file missing"})
    return FileResponse(path, media_type="audio/wav", filename=f"idea-{idea_id}.wav")


# ---------------------------------------------------------------- static planner
app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
