from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

import requests

from config import (
    SPEECHKIT_FOLDER_ID,
    SPEECHKIT_IAM_TOKEN,
    SPEECHKIT_LANG,
    SPEECHKIT_VOICE,
    TTS_PROVIDER,
)

# Set your preferred Spanish macOS voice here after testing with `say -v "?"`
MACOS_SPANISH_VOICE = "Paulina"

_SPANISH_MARKERS = {
    "hola", "gracias", "buenos", "buenas", "quiero", "puedo", "tengo",
    "eres", "somos", "café", "mañana", "amigo", "amiga", "por favor",
    "cómo", "dónde", "cuándo", "porque", "aunque", "también", "usted",
    "ustedes", "nosotros", "vosotros", "señor", "señora", "pedido",
    "hablar", "comer", "vivir", "agua", "comida", "desayuno", "almuerzo",
    "cena", "cuenta", "hotel", "grande", "pequeño", "quieres", "necesito",
}


def _normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def looks_like_spanish(text: str) -> bool:
    t = _normalize_spaces(text)
    if not t:
        return False

    if any(ch in t for ch in "¿¡áéíóúÁÉÍÓÚñÑüÜ"):
        return True

    lower = t.lower()

    if any(marker in lower for marker in _SPANISH_MARKERS):
        return True

    latin_words = re.findall(r"[a-zA-ZñÑáéíóúÁÉÍÓÚüÜ]+", lower)
    if not latin_words:
        return False

    hits = sum(1 for word in latin_words if word in _SPANISH_MARKERS)
    return hits >= 1


def _preserve_case(source: str, target: str) -> str:
    if not source:
        return target
    if source.isupper():
        return target.upper()
    if source[:1].isupper():
        return target[:1].upper() + target[1:]
    return target


def _transliterate_word(word: str) -> str:
    original = word
    w = word.lower()

    if not w:
        return ""

    w = (
        w.replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ü", "u")
    )

    replacements = [
        ("que", "ке"),
        ("qui", "ки"),
        ("gue", "ге"),
        ("gui", "ги"),
        ("ll", "й"),
        ("rr", "рр"),
        ("ch", "ч"),
        ("sh", "ш"),
        ("ph", "ф"),
        ("qu", "к"),
        ("ñ", "нь"),
    ]
    for src, dst in replacements:
        w = w.replace(src, dst)

    result = []
    i = 0

    while i < len(w):
        ch = w[i]
        next_ch = w[i + 1] if i + 1 < len(w) else ""

        if ch == "h":
            i += 1
            continue

        if ch == "c":
            result.append("с" if next_ch in {"e", "i"} else "к")
            i += 1
            continue

        if ch == "g":
            result.append("х" if next_ch in {"e", "i"} else "г")
            i += 1
            continue

        if ch == "j":
            result.append("х")
            i += 1
            continue

        if ch == "z":
            result.append("с")
            i += 1
            continue

        if ch == "y":
            if i == len(w) - 1 or next_ch in "aeiou":
                result.append("й")
            else:
                result.append("и")
            i += 1
            continue

        if ch == "r":
            result.append("р")
            i += 1
            continue

        if ch == "v":
            result.append("б")
            i += 1
            continue

        if ch == "x":
            result.append("кс")
            i += 1
            continue

        if ch == "w":
            result.append("у")
            i += 1
            continue

        if ch == "q":
            result.append("к")
            i += 1
            continue

        single_map = {
            "a": "а",
            "b": "б",
            "d": "д",
            "e": "э",
            "f": "ф",
            "i": "и",
            "k": "к",
            "l": "л",
            "m": "м",
            "n": "н",
            "o": "о",
            "p": "п",
            "s": "с",
            "t": "т",
            "u": "у",
        }

        result.append(single_map.get(ch, ch))
        i += 1

    translit = "".join(result)
    translit = translit.replace("  ", " ").strip()
    return _preserve_case(original, translit)


def spanish_to_russian_translit(text: str) -> str:
    text = _normalize_spaces(text)
    if not text:
        return ""

    tokens = re.findall(r"[A-Za-zÁÉÍÓÚáéíóúÑñÜü]+|[^A-Za-zÁÉÍÓÚáéíóúÑñÜü]+", text)
    out = []

    for token in tokens:
        if re.fullmatch(r"[A-Za-zÁÉÍÓÚáéíóúÑñÜü]+", token):
            out.append(_transliterate_word(token))
        else:
            out.append(token)

    translit = "".join(out)
    translit = re.sub(r"\s+", " ", translit).strip()
    return translit


def _tts_cache_dir() -> Path:
    cache_dir = Path(tempfile.gettempdir()) / "juanito_tts_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def _hash_name(text: str, ext: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:18]
    return f"juanito_tts_{digest}.{ext}"


def _speechkit_generate(text: str) -> Optional[str]:
    if not SPEECHKIT_IAM_TOKEN or not SPEECHKIT_FOLDER_ID:
        return None

    cleaned = _normalize_spaces(text)
    if not cleaned:
        return None

    out_path = _tts_cache_dir() / _hash_name(cleaned + "_speechkit", "ogg")
    if out_path.exists() and out_path.stat().st_size > 0:
        return str(out_path)

    url = "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize"
    headers = {"Authorization": f"Bearer {SPEECHKIT_IAM_TOKEN}"}
    data = {
        "text": cleaned,
        "lang": SPEECHKIT_LANG,
        "voice": SPEECHKIT_VOICE,
        "folderId": SPEECHKIT_FOLDER_ID,
        "format": "oggopus",
    }

    try:
        response = requests.post(url, headers=headers, data=data, timeout=60)
        if not response.ok or not response.content:
            return None

        with open(out_path, "wb") as f:
            f.write(response.content)

        return str(out_path) if out_path.exists() and out_path.stat().st_size > 0 else None
    except Exception:
        return None


def _gtts_generate(text: str) -> Optional[str]:
    try:
        from gtts import gTTS
    except Exception:
        return None

    cleaned = _normalize_spaces(text)
    if not cleaned:
        return None

    out_path = _tts_cache_dir() / _hash_name(cleaned + "_gtts", "mp3")
    if out_path.exists() and out_path.stat().st_size > 0:
        return str(out_path)

    try:
        tts = gTTS(text=cleaned, lang="es", slow=False)
        tts.save(str(out_path))
        return str(out_path) if out_path.exists() and out_path.stat().st_size > 0 else None
    except Exception:
        return None


def _macos_say_generate(text: str) -> Optional[str]:
    if sys.platform != "darwin":
        return None

    say_bin = shutil.which("say")
    if not say_bin:
        return None

    afconvert_bin = shutil.which("afconvert")

    cleaned = _normalize_spaces(text)
    if not cleaned:
        return None

    cache_dir = _tts_cache_dir()
    wav_path = cache_dir / _hash_name(cleaned + "_macos", "wav")
    aiff_path = cache_dir / _hash_name(cleaned + "_macos_tmp", "aiff")

    if wav_path.exists() and wav_path.stat().st_size > 0:
        return str(wav_path)

    # Only Spanish voices first
    voices_to_try = [
        MACOS_SPANISH_VOICE,
        "Monica",
        "Paulina",
        "Jorge",
        "Marisol",
        "Luciana",
        "Diego",
    ]

    # remove duplicates while preserving order
    unique_voices = []
    for voice in voices_to_try:
        if voice and voice not in unique_voices:
            unique_voices.append(voice)

    for voice in unique_voices:
        cmd = [say_bin, "-v", voice, "-o", str(aiff_path), cleaned]

        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)

            if not aiff_path.exists() or aiff_path.stat().st_size == 0:
                continue

            if afconvert_bin:
                try:
                    subprocess.run(
                        [
                            afconvert_bin,
                            "-f",
                            "WAVE",
                            "-d",
                            "LEI16@22050",
                            str(aiff_path),
                            str(wav_path),
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    if wav_path.exists() and wav_path.stat().st_size > 0:
                        return str(wav_path)
                except Exception:
                    pass

            return str(aiff_path)

        except Exception:
            continue

    return None


def generate_tts_audio(text: str) -> Optional[str]:
    cleaned = _normalize_spaces(text)
    if not cleaned:
        return None

    if not looks_like_spanish(cleaned):
        return None

    provider = (TTS_PROVIDER or "").strip().lower()

    if provider == "speechkit":
        return _speechkit_generate(cleaned)

    if provider == "gtts":
        return _gtts_generate(cleaned)

    if provider == "macos":
        return _macos_say_generate(cleaned)

    return (
        _macos_say_generate(cleaned)
        or _speechkit_generate(cleaned)
        or _gtts_generate(cleaned)
    )