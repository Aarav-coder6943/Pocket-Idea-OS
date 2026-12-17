# ============================================================================
# Pocket Idea OS — offline speech-to-text (faster-whisper)
# Fully local: model downloads ONCE from Hugging Face, then works offline.
# GPU (CUDA float16) preferred; automatic CPU (int8) fallback.
# Verified API: faster-whisper 1.2.1  ->  WhisperModel(...).transcribe(...)
# ============================================================================
import logging
import threading
from pathlib import Path
from typing import Optional

import config

log = logging.getLogger("transcriber")

_model = None
_device = "cpu"
_compute = "int8"
_lock = threading.Lock()
_load_error: Optional[str] = None
_ready = threading.Event()


def _load_worker() -> None:
    """Background model load so the server starts instantly."""
    global _model, _device, _compute, _load_error
    try:
        from faster_whisper import WhisperModel  # import here: slow, do it off-request

        want_device = config.WHISPER_DEVICE
        device = want_device
        if device == "auto":
            try:
                import ctranslate2
                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"

        if device == "cuda":
            compute = config.WHISPER_COMPUTE or "float16"
            try:
                log.info("Loading whisper '%s' on GPU (%s)...", config.WHISPER_MODEL, compute)
                _model = WhisperModel(config.WHISPER_MODEL, device="cuda", compute_type=compute)
                _device, _compute = "cuda", compute
                _ready.set()
                return
            except Exception as e:  # missing CUDA/cuDNN DLLs, OOM, etc.
                log.warning("GPU load failed (%s) — falling back to CPU.", e)

        device, compute = "cpu", (config.WHISPER_COMPUTE or "int8")
        log.info("Loading whisper '%s' on CPU (%s)...", config.WHISPER_MODEL, compute)
        _model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type=compute)
        _device, _compute = "cpu", compute
        _ready.set()
    except Exception as e:
        _load_error = str(e)
        log.error("Whisper model failed to load: %s", e)
        _ready.set()  # unblock waiters; they check _model/_load_error


def start_loading() -> None:
    threading.Thread(target=_load_worker, daemon=True, name="whisper-loader").start()


def wait_ready(timeout: float = 120.0) -> bool:
    """Block until the model attempt finished. True if a model is available."""
    _ready.wait(timeout)
    return _model is not None


def status() -> dict:
    if not _ready.is_set():
        state = "loading"
    elif _model is None:
        state = "error"
    else:
        state = "ready"
    return {
        "state": state,
        "model": config.WHISPER_MODEL,
        "device": _device,
        "compute": _compute,
        "error": _load_error,
    }


def _reload_on_cpu() -> None:
    """Swap the model to CPU int8. Used when GPU fails AT INFERENCE TIME
    (e.g. missing cublas/cuDNN DLLs — a failure the constructor may not raise)."""
    global _model, _device, _compute
    from faster_whisper import WhisperModel
    with _lock:
        log.warning("GPU inference failed — reloading model on CPU (int8).")
        _model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
        _device, _compute = "cpu", "int8"


def _run(wav_path: Path) -> tuple[Optional[str], Optional[str], Optional[str]]:
    segments, info = _model.transcribe(
        str(wav_path),
        beam_size=5,
        vad_filter=True,                    # skip silence: faster + fewer hallucinations
        condition_on_previous_text=False,     # avoid repetition loops on short clips
    )
    text = " ".join(seg.text.strip() for seg in segments).strip()  # consumes generator
    if not text:
        return "", info.language, "empty"      # recognized but no speech found
    return text, info.language, None


def transcribe(wav_path: Path) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Transcribe a WAV file offline.
    Returns (transcript, language, error). transcript is None on failure.
    Never logs transcript contents.
    """
    if not wait_ready(60.0):
        return None, None, f"model not loaded: {_load_error or 'unknown'}"
    try:
        return _run(wav_path)
    except Exception as e:
        if _device == "cuda":
            # GPU blew up mid-inference (DLLs, OOM...): retry once on CPU.
            log.warning("GPU inference raised: %s", e)
            try:
                _reload_on_cpu()
                return _run(wav_path)
            except Exception as e2:
                return None, None, f"transcription failed after CPU fallback: {e2}"
        return None, None, f"transcription failed: {e}"
