"""The real application with only the AI models replaced, so tests need no graphics card and no quota.
The fake keeps the real one-at-a-time GPU lock and the real subprocess call."""
import os
import sys
import time
from pathlib import Path

from app import ai, config

assert ":5545/" in config.DATABASE_URL or config.DATABASE_URL.startswith("sqlite"), "tests must never use the real database"
assert ":8085" not in config.FHIR_URL, "tests must never use the real FHIR server"
os.environ["AGY_PATH"] = sys.executable
FAKE = str(Path(__file__).with_name("fake_agy.py"))


real_run_limited = ai.run_limited


def run_limited(cmd, cwd, seconds):
    assert cmd[0] == sys.executable, "tests must never call the real AI"
    return real_run_limited([sys.executable, "-I", FAKE, *cmd[1:]], cwd, seconds)


def transcribe(wav, language="fr"):
    with ai._gpu:
        time.sleep(float(os.getenv("FAKE_STT_SECONDS", "1")))
    return "Transcription simulée", language or "fr"


def vocal_distress(wav):
    with ai._gpu:
        time.sleep(0.2)
    return {"stress": 0.2, "emotions": [{"label": "neutre", "score": 0.9}]}


ai.run_limited = run_limited
ai.transcribe, ai.vocal_distress = transcribe, vocal_distress
ai.warm_whisper = ai.warm_emotion = lambda: None

from app.main import app  # noqa: E402,F401
