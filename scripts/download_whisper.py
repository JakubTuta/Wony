"""
Download the faster-whisper (STT) model to the Hugging Face cache.

Run once after initial setup (setup.py does this automatically for the
"Voice I/O" feature):
    python scripts/download_whisper.py

Picks the same model faster-whisper would pick at runtime (see
helpers/system/compute.py:stt_device + helpers/voice/recognizer.py:_build_model) — GPU
machines get distil-large-v3, CPU-only machines get distil-small.en.
Downloading here means the runtime path can load with
local_files_only=True and never touch the network again.
"""

import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _has_nvidia_gpu() -> bool:
    return shutil.which("nvidia-smi") is not None


def meetings_model() -> None:
    """The multilingual model meeting notes use (helpers/voice/transcripts.py)."""
    from faster_whisper import WhisperModel

    from helpers.voice.transcripts import model_choice

    name, device, compute_type = model_choice()
    print(f"  Downloading speech model '{name}' ({device}/{compute_type})...")
    try:
        WhisperModel(name, device=device, compute_type=compute_type)
    except Exception as e:
        print(f"  ERROR downloading '{name}': {e}")
        if device == "cpu":
            sys.exit(1)
        WhisperModel("small", device="cpu", compute_type="int8")
    print("  done           speech model for meetings cached.")


def main() -> None:
    if "--meetings" in sys.argv:
        meetings_model()
        return

    from faster_whisper import WhisperModel

    gpu = _has_nvidia_gpu()

    # English-only distillations — mirrors helpers/voice/recognizer.py.
    if gpu:
        model_size, device, compute_type = "distil-large-v3", "cuda", "float16"
    else:
        model_size, device, compute_type = "distil-small.en", "cpu", "int8"

    print(f"  Downloading STT model '{model_size}' ({device}/{compute_type})...")
    print("  (this can take a few minutes on the first run — model is ~0.5-1.5 GB)")
    try:
        WhisperModel(model_size, device=device, compute_type=compute_type)
    except Exception as e:
        print(f"  ERROR downloading '{model_size}': {e}")
        if gpu:
            print("  Falling back to CPU model download so voice mode still has something cached...")
            try:
                WhisperModel("distil-small.en", device="cpu", compute_type="int8")
            except Exception as e2:
                print(f"  ERROR downloading fallback 'distil-small.en': {e2}")
                sys.exit(1)
        else:
            sys.exit(1)

    print(f"  done           STT model '{model_size}' cached.")


if __name__ == "__main__":
    main()
