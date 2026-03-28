import os
from pathlib import Path


def _load_env_file() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")

        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()

# Ollama
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3:latest").strip()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip()

# XP
XP_TRANSLATE = int(os.getenv("XP_TRANSLATE", "1"))
XP_QUIZ_CORRECT = int(os.getenv("XP_QUIZ_CORRECT", "3"))
XP_QUIZ_WRONG = int(os.getenv("XP_QUIZ_WRONG", "-3"))

# Media / storage
BASE_DIR = Path(__file__).resolve().parent
IMAGES_DIR = str((BASE_DIR / "media").resolve())
JUANITO_DATA_FILE = str((BASE_DIR / "data" / "juanito_data.json").resolve())

# TTS
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "none").strip().lower()
SPEECHKIT_IAM_TOKEN = os.getenv("SPEECHKIT_IAM_TOKEN", "").strip()
SPEECHKIT_FOLDER_ID = os.getenv("SPEECHKIT_FOLDER_ID", "").strip()
SPEECHKIT_VOICE = os.getenv("SPEECHKIT_VOICE", "alena").strip()
SPEECHKIT_LANG = os.getenv("SPEECHKIT_LANG", "es-ES").strip()

# Gradio
GRADIO_SERVER_NAME = os.getenv("GRADIO_SERVER_NAME", "127.0.0.1").strip()
GRADIO_SERVER_PORT = int(os.getenv("GRADIO_SERVER_PORT", "7860"))
GRADIO_SHARE = os.getenv("GRADIO_SHARE", "false").strip().lower() == "true"

# Demo user
DEFAULT_USER_ID = int(os.getenv("DEFAULT_USER_ID", "1"))