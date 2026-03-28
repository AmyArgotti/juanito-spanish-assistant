from __future__ import annotations

from typing import Dict, List
import json
import re
import requests

from config import OLLAMA_BASE_URL, OLLAMA_MODEL


class LLMError(RuntimeError):
    pass


def detect_lang(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return "ru"

    if any(ch in t for ch in "¿¡áéíóúÁÉÍÓÚñÑüÜ"):
        return "es"

    latin = sum(c.isalpha() and ("a" <= c.lower() <= "z") for c in t)
    cyr = sum(("а" <= c.lower() <= "я") or c.lower() == "ё" for c in t)
    return "es" if latin > cyr else "ru"


def _ollama_generate(prompt: str) -> str:
    url = f"{OLLAMA_BASE_URL.rstrip('/')}/api/generate"
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
    }

    try:
        r = requests.post(url, json=payload, timeout=120)

        if not r.ok:
            try:
                body = r.json()
            except Exception:
                body = r.text
            raise LLMError(f"Ollama HTTP {r.status_code}: {body}")

        data = r.json()
        return (data.get("response") or "").strip()

    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"Ollama error: {e}") from e


def llm_translate_pedagogical(text: str, src_lang: str) -> str:
    src_lang = (src_lang or "ru").lower()

    if src_lang == "es":
        prompt = (
            "Ты — очень аккуратный преподаватель испанского языка для русскоязычных учеников.\n"
            "Нужно обработать испанский текст ученика.\n"
            "Если в испанском есть опечатки, ошибки или пропуски ударений, "
            "нужно понять вероятный правильный вариант и всё равно дать точный ответ.\n"
            "Всегда отвечай по-русски, кроме поля ПереводИсправленный, где должен быть испанский текст.\n\n"
            f"Текст ученика:\n{text}\n\n"
            "Верни ответ СТРОГО в таком формате:\n"
            "Исправление: <если исправление не нужно, напиши: нет>\n"
            "Перевод: <точный русский перевод исходного смысла>\n"
            "ПереводИсправленный: <исправленный испанский вариант или исходный текст>\n"
            "Направление: ES->RU\n"
            "Контекст: <коротко объясни смысл по-русски>\n"
            "Объяснение: <объясни по-русски важную лексику, ошибку или грамматику>\n"
            "Подсказка: <очень короткий совет для запоминания>\n"
        )
    else:
        prompt = (
            "Ты — очень аккуратный преподаватель испанского языка для русскоязычных учеников.\n"
            "Нужно перевести русский текст на естественный испанский язык.\n"
            "Всегда отвечай по-русски, кроме самого испанского перевода.\n\n"
            f"Русский текст:\n{text}\n\n"
            "Верни ответ СТРОГО в таком формате:\n"
            "Исправление: нет\n"
            "Перевод: <естественный испанский перевод>\n"
            "ПереводИсправленный: <тот же испанский перевод>\n"
            "Направление: RU->ES\n"
            "Контекст: <коротко объясни ситуацию по-русски>\n"
            "Объяснение: <объясни по-русски важное слово, форму или смысл>\n"
            "Подсказка: <очень короткий совет для запоминания>\n"
        )

    out = _ollama_generate(prompt)

    if "Перевод:" not in out:
        direction = "ES->RU" if src_lang == "es" else "RU->ES"
        out = (
            "Исправление: нет\n"
            f"Перевод: {out.strip()}\n"
            f"ПереводИсправленный: {text.strip()}\n"
            f"Направление: {direction}\n"
            "Контекст: —\n"
            "Объяснение: —\n"
            "Подсказка: —"
        )

    return out.strip()


def generate_new_words(topic_ru: str = "повседневная жизнь", n: int = 8) -> List[Dict[str, str]]:
    prompt = (
        "Ты преподаватель испанского языка для русскоязычных учеников.\n"
        f"Сгенерируй {n} полезных испанских слов или коротких фраз уровня A1-A2 по теме: {topic_ru}.\n"
        "Очень важно: испанский должен быть грамматически корректным и естественным.\n"
        "Русский перевод должен быть точным и естественным.\n"
        "Верни СТРОГО JSON-массив объектов с ключами es и ru.\n"
        "Пример:\n"
        '[{"es":"hola","ru":"привет"},{"es":"tomar un café","ru":"пить кофе"}]\n'
        "Без markdown и без лишнего текста.\n"
    )

    raw = _ollama_generate(prompt)
    raw = _extract_json_array(raw)

    try:
        arr = json.loads(raw)
    except Exception as e:
        raise LLMError(f"LLM did not return JSON array: {e}\nRAW:\n{raw}") from e

    if not isinstance(arr, list):
        raise LLMError("LLM returned non-list JSON")

    out: List[Dict[str, str]] = []
    for it in arr:
        if not isinstance(it, dict):
            continue
        es = str(it.get("es", "")).strip()
        ru = str(it.get("ru", "")).strip()
        if es and ru:
            out.append({"es": es, "ru": ru})

    if not out:
        raise LLMError("LLM returned empty words list")

    return out


def check_answer_semantic(source_text: str, expected_answer: str, user_answer: str, direction: str) -> bool:
    prompt = (
        "Ты проверяешь ответ ученика по переводу.\n"
        "Считай ответ правильным, если смысл совпадает.\n"
        "Игнорируй небольшие различия в формулировке, порядке слов и форме обращения.\n"
        "Но не считай правильным ответ с другим смыслом.\n\n"
        f"Направление: {direction}\n"
        f"Исходный текст: {source_text}\n"
        f"Ожидаемый ответ: {expected_answer}\n"
        f"Ответ ученика: {user_answer}\n\n"
        "Верни только одно слово: YES или NO.\n"
    )

    try:
        raw = _ollama_generate(prompt).strip().upper()
    except Exception:
        return False

    return raw.startswith("YES")


def _extract_json_array(raw: str) -> str:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"```$", "", raw).strip()

    if "[" in raw and "]" in raw:
        raw = raw[raw.find("["): raw.rfind("]") + 1]

    return raw