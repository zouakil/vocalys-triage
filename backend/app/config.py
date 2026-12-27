"""Configuration. Models and ffmpeg are read from the parent project, never written."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

ASSETS_DIR = Path(os.getenv("ASSETS_DIR", ROOT.parent)).resolve()
WHISPER_FILE = ASSETS_DIR / "models" / "whisper" / "large-v3-turbo.pt"
EMOTION_DIR = ASSETS_DIR / "models" / "emotion"
FFMPEG_DIR = ASSETS_DIR / "tools" / "ffmpeg"

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
AUDIO_DIR = DATA_DIR / "audio"
DIST_DIR = ROOT / "frontend" / "dist"

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://triage:triage-dev@127.0.0.1:5544/triage")
FHIR_URL = os.getenv("FHIR_URL", "http://127.0.0.1:8085/fhir").rstrip("/")
AGY_MODEL = os.getenv("AGY_MODEL", "gemini-4-hydrogen-low")
AGY_EFFORT = os.getenv("AGY_EFFORT", "low")
AGY_TIMEOUT = int(os.getenv("AGY_TIMEOUT_SECONDS", "60"))
BACKGROUND = os.getenv("TRIAGE_BACKGROUND", "1") == "1"

MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_AUDIO_SECONDS = 180
SESSION_HOURS = 12
DEMO = os.getenv("DEMO", "0") == "1"  # demo accounts with a known password
LOGIN_TRIES, LOGIN_WAIT = 5, 60  # wrong passwords, then seconds to wait
TRANSCRIBE_SLOTS = 4  # previews running or waiting for the graphics card

if FFMPEG_DIR.exists():  # Whisper calls "ffmpeg" by name
    os.environ["PATH"] = f"{FFMPEG_DIR}{os.pathsep}{os.environ.get('PATH', '')}"
