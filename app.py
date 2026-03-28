from __future__ import annotations

import os
import time
from typing import Any, Dict, List

import gradio as gr

from config import (
    DEFAULT_USER_ID,
    GRADIO_SERVER_NAME,
    GRADIO_SERVER_PORT,
    GRADIO_SHARE,
)
from images import list_media_files, next_juanito_image, random_juanito_image
from storage import Storage
from tts import generate_tts_audio
from services.assistant_service import assistant_reply
from services.learn_service import (
    next_learning_item,
    repeat_last_learning_audio,
    start_learning,
)
from services.quiz_service import answer_quiz, next_quiz_question
from services.reminder_service import create_reminder
from services.translate_service import translate_text


storage = Storage()

MEDIA_CAPTIONS = {
    "juanito.jpg": "Портрет Juanito — мягкий и узнаваемый образ учебного помощника.",
    "juanito1.jpg": "Juanito сопровождает ученика в режиме перевода и объяснения.",
    "juanito2.jpg": "Спокойная атмосфера обучения и мягкий визуальный ритм интерфейса.",
    "juanito3.jpg": "Режим повторения слов, фраз и коротких диалогов.",
    "juanito4.jpg": "Juanito напоминает вернуться к испанскому вовремя.",
}

TOPIC_CHOICES = [
    "повседневная жизнь",
    "путешествия",
    "кафе и еда",
    "знакомство",
    "дом и быт",
    "работа и учеба",
]

REMINDER_UNIT_LABELS = {
    "Минуты": "minutes",
    "Часы": "hours",
    "Дни": "days",
}

TELEGRAM_BOT_URL = "https://t.me/juanito_es_bot"


def _audio_or_none(text: str | None) -> str | None:
    if not text:
        return None
    try:
        return generate_tts_audio(text)
    except Exception:
        return None


def _safe_image(path: str | None) -> str | None:
    return path if path else None


def _option_updates(options: List[str] | None, visible: bool) -> List[dict]:
    options = options or []
    labels = options[:4] + ["", "", "", ""]
    labels = labels[:4]
    return [
        gr.update(value=f"A · {labels[0]}", visible=visible and bool(labels[0])),
        gr.update(value=f"B · {labels[1]}", visible=visible and bool(labels[1])),
        gr.update(value=f"C · {labels[2]}", visible=visible and bool(labels[2])),
        gr.update(value=f"D · {labels[3]}", visible=visible and bool(labels[3])),
    ]


def _strip_quiz_prefix(label: str) -> str:
    label = (label or "").strip()
    if "·" in label:
        return label.split("·", 1)[1].strip()
    return label


def _quiz_ui_from_result(result: Dict[str, Any]) -> tuple:
    message = result.get("message", "")
    audio = _audio_or_none(result.get("audio_text", ""))
    image = _safe_image(result.get("image"))
    options = result.get("options", [])
    btn_updates = _option_updates(options, visible=bool(options))
    next_btn_update = gr.update(interactive=True)

    return (
        message,
        audio,
        image,
        *btn_updates,
        next_btn_update,
    )


def _format_datetime(ts: int) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(int(ts)))


def _render_section_label(title: str, subtitle: str) -> str:
    return (
        '<div class="section-wrap">'
        f'<div class="section-kicker">{title}</div>'
        f'<p class="section-subtitle">{subtitle}</p>'
        "</div>"
    )


def _due_reminders(user_id: int) -> list:
    now = int(time.time())
    return [
        item
        for item in storage.get_user_pending_reminders(user_id)
        if item.remind_at_ts <= now
    ]


def _stats_side_html(user_id: int) -> str:
    s = storage.get_stats(user_id)
    vocab_items = storage.get_vocab_items(user_id)
    total_vocab = len(vocab_items)
    learned = sum(1 for it in vocab_items if getattr(it, "learned", False))
    due_reminders = len(_due_reminders(user_id))
    pending_quiz = len(storage.quiz_pool(user_id))

    cards = [
        ("XP", str(s.xp)),
        ("Серия", str(s.streak_days)),
        ("Словарь", str(total_vocab)),
        ("Освоено", str(learned)),
        ("Квиз", str(pending_quiz)),
        ("Повторить", str(due_reminders)),
    ]

    body = "".join(
        (
            '<div class="stat-card">'
            f'<div class="stat-label">{label}</div>'
            f'<div class="stat-value">{value}</div>'
            "</div>"
        )
        for label, value in cards
    )
    return f'<div class="stats-grid side">{body}</div>'


def _stats_full_html(user_id: int) -> str:
    s = storage.get_stats(user_id)
    vocab_items = storage.get_vocab_items(user_id)
    total_vocab = len(vocab_items)
    learned = sum(1 for it in vocab_items if getattr(it, "learned", False))
    seen = sum(1 for it in vocab_items if getattr(it, "seen_in_learn", False))
    due_reminders = len(_due_reminders(user_id))
    upcoming_reminders = len(storage.get_user_pending_reminders(user_id))
    pending_quiz = len(storage.quiz_pool(user_id))

    cards = [
        ("XP", str(s.xp)),
        ("Серия", str(s.streak_days)),
        ("Переводы", str(s.translations)),
        ("Верно", str(getattr(s, "quiz_correct", 0))),
        ("Ошибки", str(getattr(s, "quiz_wrong", 0))),
        ("Карточек", str(total_vocab)),
        ("Показано", str(seen)),
        ("Освоено", str(learned)),
        ("В квизе", str(pending_quiz)),
        ("Напоминания", str(upcoming_reminders)),
        ("Срочно", str(due_reminders)),
    ]

    body = "".join(
        (
            '<div class="stat-card">'
            f'<div class="stat-label">{label}</div>'
            f'<div class="stat-value">{value}</div>'
            "</div>"
        )
        for label, value in cards
    )

    return (
        '<div class="section-wrap">'
        '<div class="section-kicker">Прогресс</div>'
        '<p class="section-subtitle">Единая панель по переводу, обучению, квизу и повторению.</p>'
        f'<div class="stats-grid large">{body}</div>'
        "</div>"
    )


def _render_reminders_html(user_id: int) -> str:
    pending = sorted(
        storage.get_user_pending_reminders(user_id),
        key=lambda item: item.remind_at_ts,
    )
    due_ids = {item.id for item in _due_reminders(user_id)}

    if not pending:
        return (
            '<div class="empty-state">'
            "<h3>Пока нет активных напоминаний</h3>"
            "<p>Добавь маленькое напоминание для слов, фраз или квиза — Juanito поможет держать ритм.</p>"
            "</div>"
        )

    cards = []
    for item in pending[:8]:
        status = "Сейчас актуально" if item.id in due_ids else "Запланировано"
        state_class = "due" if item.id in due_ids else "scheduled"
        cards.append(
            '<div class="reminder-card">'
            f'<div class="reminder-badge {state_class}">{status}</div>'
            f"<h4>{item.text}</h4>"
            f"<p>{_format_datetime(item.remind_at_ts)}</p>"
            "</div>"
        )

    return '<div class="reminders-grid">' + "".join(cards) + "</div>"


def _render_due_reminders_markdown(user_id: int) -> str:
    due = sorted(_due_reminders(user_id), key=lambda item: item.remind_at_ts)
    if not due:
        return (
            "## Напоминания\n\n"
            "Сейчас нет срочных повторений. Можно спокойно продолжать урок."
        )

    lines = [
        "## Пора вернуться к испанскому",
        "",
        "Juanito подготовил напоминания, которые уже наступили:",
        "",
    ]
    for item in due[:6]:
        lines.append(f"- **{item.text}** · {_format_datetime(item.remind_at_ts)}")
    return "\n".join(lines)


def _media_gallery_items() -> list[tuple[str, str]]:
    items = []
    for path in list_media_files():
        filename = os.path.basename(path)
        items.append((path, MEDIA_CAPTIONS.get(filename, "Juanito в учебном режиме.")))
    return items


def _media_overview_html() -> str:
    images = list_media_files()
    if not images:
        return (
            '<div class="empty-state">'
            "<h3>Медиа не найдено</h3>"
            "<p>Добавь фотографии Juanito в папку media, чтобы галерея появилась в приложении.</p>"
            "</div>"
        )

    cards = []
    for path in images:
        filename = os.path.basename(path)
        cards.append(
            '<div class="media-note">'
            f"<h4>{filename}</h4>"
            f"<p>{MEDIA_CAPTIONS.get(filename, 'Juanito поддерживает учебный процесс.')}</p>"
            "</div>"
        )

    return (
        '<div class="section-wrap">'
        '<div class="section-kicker">Медиа-библиотека</div>'
        '<p class="section-subtitle">Образ Juanito усиливает бренд проекта и делает обучение теплее и живее.</p>'
        f"<div>{''.join(cards)}</div>"
        "</div>"
    )


def _landing_html() -> str:
    return f"""
    <div class="hero-wrap">
        <div class="eyebrow">Juanito</div>
        <h1 class="hero-title">Переводите. Понимайте. Запоминайте.</h1>
        <p class="hero-subtitle">
            Один интерфейс для перевода, объяснений, словаря, аудио и короткой практики —
            чтобы испанский входил в повседневность естественно.
        </p>

        <div class="hero-actions">
            <a class="hero-link primary" href="{TELEGRAM_BOT_URL}" target="_blank" rel="noopener noreferrer">
                Открыть Juanito в Telegram
            </a>
            <a class="hero-link secondary" href="#app-shell">
                Открыть веб-версию
            </a>
        </div>

        <div class="hero-pill-row">
            <div class="hero-pill">RU ↔ ES</div>
            <div class="hero-pill">Контекст</div>
            <div class="hero-pill">Словарь</div>
            <div class="hero-pill">Квиз</div>
            <div class="hero-pill">Аудио</div>
            <div class="hero-pill">Практика</div>
        </div>

        <div class="landing-cards">
            <div class="landing-card">
                <div class="landing-overline">Translate</div>
                <div class="landing-title">Понимать, а не просто переводить</div>
                <div class="landing-text">
                    Перевод фраз с пояснением смысла, интонации и употребления в живой речи.
                </div>
            </div>
            <div class="landing-card">
                <div class="landing-overline">Learn</div>
                <div class="landing-title">Собирать свой словарь</div>
                <div class="landing-text">
                    Полезные слова и выражения сохраняются и превращаются в материал для дальнейшей практики.
                </div>
            </div>
            <div class="landing-card">
                <div class="landing-overline">Practice</div>
                <div class="landing-title">Закреплять через действие</div>
                <div class="landing-text">
                    Короткие задания, квиз и аудио помогают быстрее перевести новые слова в активную речь.
                </div>
            </div>
        </div>
    </div>
    """


def load_home(user_id: int) -> tuple:
    hero = next_juanito_image() or random_juanito_image()
    return (
        _landing_html(),
        _safe_image(hero),
        _stats_side_html(user_id),
        _stats_full_html(user_id),
        _render_due_reminders_markdown(user_id),
        _render_reminders_html(user_id),
        _media_gallery_items(),
        _media_overview_html(),
    )


def rotate_image() -> str | None:
    return _safe_image(next_juanito_image() or random_juanito_image())


def assistant_send(
    user_message: str,
    history: List[tuple[str, str]] | None,
) -> tuple:
    user_message = (user_message or "").strip()
    history = history or []

    if not user_message:
        return history, "", None

    reply = assistant_reply(user_message, history)
    history = history + [(user_message, reply)]

    return history, "", None


def assistant_clear() -> tuple:
    return [], "", None


def do_translate(user_id: int, text: str) -> tuple:
    result = translate_text(storage, user_id, text)
    message = result.get("message", "Нет ответа.")
    audio = _audio_or_none(result.get("audio_text", ""))
    audio_note = "Аудио готово." if audio else "Аудио сейчас недоступно."
    return (
        message,
        audio,
        audio_note,
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def clear_translate(user_id: int) -> tuple:
    return "", None, "", _stats_side_html(user_id), _stats_full_html(user_id)


def learn_start(user_id: int, topic_ru: str) -> tuple:
    result = start_learning(storage, user_id, topic_ru=topic_ru)
    message = result.get("message", "")
    audio = _audio_or_none(result.get("audio_text", ""))
    audio_note = "Аудио готово." if audio else "Аудио сейчас недоступно."
    return (
        message,
        audio,
        audio_note,
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def learn_next(user_id: int, topic_ru: str) -> tuple:
    result = next_learning_item(storage, user_id, topic_ru=topic_ru)
    message = result.get("message", "")
    audio = _audio_or_none(result.get("audio_text", ""))
    audio_note = "Аудио готово." if audio else "Аудио сейчас недоступно."
    return (
        message,
        audio,
        audio_note,
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def learn_repeat_audio(user_id: int) -> tuple:
    result = repeat_last_learning_audio(storage, user_id)
    message = result.get("message", "")
    audio = _audio_or_none(result.get("audio_text", ""))
    audio_note = "Аудио готово." if audio else "Аудио сейчас недоступно."
    return (
        message,
        audio,
        audio_note,
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def learn_clear(user_id: int) -> tuple:
    return "", None, "", _stats_side_html(user_id), _stats_full_html(user_id)


def quiz_next(user_id: int) -> tuple:
    result = next_quiz_question(storage, user_id)
    quiz_ui = _quiz_ui_from_result(result)
    return (
        *quiz_ui,
        gr.update(value=""),
        "Ответь кнопкой или напиши ответ текстом ниже.",
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def quiz_answer_from_option(user_id: int, selected_answer: str) -> tuple:
    clean_answer = _strip_quiz_prefix(selected_answer)
    result = answer_quiz(storage, user_id, clean_answer)
    quiz_ui = _quiz_ui_from_result(result)
    return (
        *quiz_ui,
        gr.update(value=""),
        "Можно перейти к следующему вопросу.",
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def quiz_answer_from_text(user_id: int, typed_answer: str) -> tuple:
    clean_answer = (typed_answer or "").strip()
    result = answer_quiz(storage, user_id, clean_answer)
    quiz_ui = _quiz_ui_from_result(result)
    return (
        *quiz_ui,
        gr.update(value=""),
        "Ответ обработан.",
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def quiz_reset(user_id: int) -> tuple:
    storage.clear_current_quiz_item(user_id)
    btn_updates = _option_updates([], visible=False)
    return (
        "## Квиз очищен\n\nНажми **Следующий вопрос**, чтобы начать новый раунд.",
        None,
        _safe_image(random_juanito_image()),
        *btn_updates,
        gr.update(interactive=True),
        gr.update(value=""),
        "Квиз сброшен.",
        _stats_side_html(user_id),
        _stats_full_html(user_id),
    )


def refresh_stats(user_id: int) -> tuple:
    return (
        _stats_side_html(user_id),
        _stats_full_html(user_id),
        _render_due_reminders_markdown(user_id),
        _render_reminders_html(user_id),
    )


def add_reminder_action(
    user_id: int,
    text: str,
    amount: float,
    unit_label: str,
) -> tuple:
    normalized_amount = int(amount or 0)
    unit = REMINDER_UNIT_LABELS.get(unit_label, "hours")
    result = create_reminder(storage, user_id, text, normalized_amount, unit)

    if result.get("ok"):
        when = _format_datetime(result["remind_at_ts"])
        message = (
            "## Напоминание сохранено\n\n"
            f"**Что повторить:** {text.strip()}\n\n"
            f"**Когда:** {when}\n\n"
            "Juanito напомнит о возвращении к слову, фразе или квизу внутри приложения."
        )
        cleared_text = ""
    else:
        message = f"## Напоминание\n\n{result.get('message', 'Не удалось создать напоминание.')}"
        cleared_text = text

    return (
        message,
        cleared_text,
        _stats_side_html(user_id),
        _stats_full_html(user_id),
        _render_due_reminders_markdown(user_id),
        _render_reminders_html(user_id),
    )


def clear_all_reminders(user_id: int) -> tuple:
    storage.clear_user_reminders(user_id)
    return (
        "## Напоминания очищены\n\nСписок напоминаний пуст. Можно создать новый учебный ритм в любое время.",
        _stats_side_html(user_id),
        _stats_full_html(user_id),
        _render_due_reminders_markdown(user_id),
        _render_reminders_html(user_id),
    )


CUSTOM_CSS = """
:root {
  --bg-main: #fcf8f3;
  --bg-soft: #f8efe6;
  --bg-rose: #f7e8e7;

  --panel: rgba(255, 252, 248, 0.96);
  --panel-2: rgba(248, 240, 231, 0.94);

  --line: #e0d0bf;
  --line-strong: #ceb8a0;

  --text-main: #312b25;
  --text-soft: #655b50;
  --text-muted: #908375;

  --olive: #8f9672;
  --olive-deep: #6f7658;

  --accent-green: #b9d6a3;
  --accent-yellow: #f3dc8f;
  --accent-pink: #efc5c0;
  --accent-blue: #c7dceb;

  --shadow-xl: 0 26px 70px rgba(99, 82, 65, 0.10);
  --shadow-lg: 0 16px 42px rgba(99, 82, 65, 0.08);
  --shadow-md: 0 10px 24px rgba(99, 82, 65, 0.06);
  --shadow-sm: 0 6px 16px rgba(99, 82, 65, 0.05);

  --radius-main: 16px;
  --radius-card: 12px;
}

* {
  box-sizing: border-box;
}

html, body, .gradio-container {
  min-height: 100%;
  background:
    radial-gradient(circle at 0% 0%, rgba(239,197,192,0.15), transparent 22%),
    radial-gradient(circle at 100% 0%, rgba(185,214,163,0.12), transparent 24%),
    linear-gradient(180deg, #fdf9f4 0%, #f8efe6 52%, #f5ecdf 100%) !important;
  color: var(--text-main) !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

body {
  overflow-x: hidden;
}

.gradio-container {
  max-width: 1460px !important;
  margin: 0 auto !important;
  padding: 0 22px 32px !important;
}

/* remove default gray */
.gradio-container .block,
.gradio-container .gr-block,
.gradio-container .gr-box,
.gradio-container .gr-form,
.gradio-container .gr-group,
.gradio-container .gr-panel,
.gradio-container .gr-column,
.gradio-container .gr-row,
.gradio-container .form,
.gradio-container .wrap,
.gradio-container .contain,
.gradio-container .gap {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  color: var(--text-main) !important;
}

#app-shell {
  padding: 24px 0 28px !important;
}

/* main cards */
.hero-card,
.panel-card,
.side-card {
  background: var(--panel) !important;
  border: 1px solid var(--line) !important;
  border-radius: var(--radius-main) !important;
  box-shadow: var(--shadow-xl) !important;
  overflow: hidden !important;
  position: relative;
}

.hero-card {
  padding: 34px !important;
}

.panel-card,
.side-card {
  padding: 26px !important;
}

.hero-card > div,
.panel-card > div,
.side-card > div {
  background: transparent !important;
}

.hero-card::before,
.panel-card::before,
.side-card::before {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(135deg, rgba(255,255,255,0.08), transparent 36%);
  pointer-events: none;
}

/* hero */
.hero-wrap {
  display: flex;
  flex-direction: column;
}

.eyebrow,
.section-kicker {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: fit-content;
  padding: 8px 14px;
  border-radius: 999px;
  background: rgba(143,150,114,0.10);
  border: 1px solid rgba(143,150,114,0.28);
  color: var(--olive-deep);
  text-transform: uppercase;
  letter-spacing: 0.14em;
  font-size: 0.73rem;
  font-weight: 800;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

.hero-title {
  margin: 18px 0 14px;
  max-width: 12ch;
  color: var(--text-main);
  font-family: "Georgia", "Times New Roman", serif !important;
  font-size: clamp(2.6rem, 4.2vw, 4.2rem);
  line-height: 1.03;
  font-weight: 500 !important;
}

.hero-subtitle,
.section-subtitle,
.landing-text,
.media-note p,
.reminder-card p,
.empty-state p {
  color: var(--text-soft) !important;
  font-size: 1rem;
  line-height: 1.8;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 18px;
  margin-bottom: 8px;
}

.hero-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 46px;
  padding: 12px 18px;
  text-decoration: none !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
  font-size: 0.96rem;
  font-weight: 800;
  transition: transform 0.18s ease, box-shadow 0.18s ease, background 0.18s ease;
}

.hero-link.primary {
  background: linear-gradient(180deg, #f8eddf 0%, #ecdcc7 100%);
  color: var(--text-main) !important;
  border: 1.5px solid rgba(167,144,118,0.45);
  border-radius: var(--radius-card);
  box-shadow: 0 10px 24px rgba(120,98,78,0.08);
}

.hero-link.primary:hover {
  transform: translateY(-1px);
  background: linear-gradient(180deg, #f4e6d5 0%, #e7d4bb 100%);
  border-color: rgba(143,150,114,0.62);
  box-shadow: 0 14px 28px rgba(120,98,78,0.10);
}

.hero-link.secondary {
  background: rgba(255,251,246,0.86);
  color: var(--text-main) !important;
  border: 1px solid rgba(224,208,191,0.95);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-sm);
}

.hero-link.secondary:hover {
  transform: translateY(-1px);
  background: rgba(248,241,232,0.95);
}

.side-cta-wrap {
  margin-top: 16px;
}

.hero-link.side {
  width: 100%;
}

.hero-pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 22px;
  margin-bottom: 4px;
}

.hero-pill {
  padding: 10px 15px;
  border-radius: 999px;
  background: rgba(255,250,244,0.95);
  border: 1px solid rgba(224,208,191,0.95);
  box-shadow: var(--shadow-sm);
  color: var(--text-main);
  font-size: 0.95rem;
  font-weight: 700;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

/* cards */
.landing-cards {
  display: grid !important;
  grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
  gap: 18px !important;
  margin-top: 30px !important;
}

.landing-card,
.reminder-card,
.media-note,
.stat-card {
  background: var(--panel-2) !important;
  border: 1px solid var(--line) !important;
  border-radius: var(--radius-card) !important;
  box-shadow: var(--shadow-md) !important;
}

.landing-card {
  padding: 24px !important;
  min-height: 210px;
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}

.landing-card:hover {
  transform: translateY(-3px);
  box-shadow: 0 22px 48px rgba(99, 82, 65, 0.12) !important;
}

.landing-overline {
  margin-bottom: 14px;
  color: var(--olive-deep);
  text-transform: uppercase;
  letter-spacing: 0.14em;
  font-size: 0.72rem;
  font-weight: 800;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

.landing-title,
.media-note h4,
.reminder-card h4 {
  margin: 0 0 12px;
  color: var(--text-main);
  font-family: "Georgia", "Times New Roman", serif !important;
  font-size: 1.28rem;
  font-weight: 500 !important;
}

.section-wrap {
  display: block;
}

/* stats */
.stats-grid {
  display: grid;
  gap: 14px;
}

.stats-grid.side {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.stats-grid.large {
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  margin-top: 20px;
}

.stat-card {
  padding: 18px 18px 20px !important;
  background: linear-gradient(180deg, rgba(255,252,248,0.98), rgba(244,235,224,0.98)) !important;
}

.stat-card:nth-child(4n+1) { border-top: 4px solid var(--accent-green) !important; }
.stat-card:nth-child(4n+2) { border-top: 4px solid var(--accent-yellow) !important; }
.stat-card:nth-child(4n+3) { border-top: 4px solid var(--accent-pink) !important; }
.stat-card:nth-child(4n+4) { border-top: 4px solid var(--accent-blue) !important; }

.stat-label {
  margin-bottom: 10px;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.11em;
  font-size: 0.74rem;
  font-weight: 800;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

.stat-value {
  color: var(--text-main);
  font-family: "Inter", "Segoe UI", sans-serif !important;
  font-size: 1.7rem;
  font-weight: 800;
}

/* reminders */
.reminders-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 16px;
}

.reminder-card {
  padding: 20px;
}

.reminder-badge {
  display: inline-flex;
  padding: 7px 10px;
  margin-bottom: 14px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 800;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

.reminder-badge.due {
  background: rgba(232, 200, 168, 0.30);
  color: #8a6446;
}

.reminder-badge.scheduled {
  background: rgba(185, 214, 163, 0.22);
  color: #586046;
}

/* media */
.media-note {
  padding: 18px 20px;
  margin-top: 12px;
}

.empty-state {
  padding: 28px;
  background: rgba(255,250,244,0.96);
  border: 1px dashed var(--line-strong);
  border-radius: var(--radius-card);
}

.empty-state h3 {
  margin: 0 0 10px;
  color: var(--text-main);
  font-family: "Georgia", "Times New Roman", serif !important;
  font-weight: 500 !important;
}

/* markdown */
.gr-markdown,
.gr-markdown > div,
.prose {
  background: var(--panel) !important;
  border: 1px solid var(--line) !important;
  border-radius: var(--radius-card) !important;
  color: var(--text-main) !important;
  box-shadow: var(--shadow-md) !important;
}

.gr-markdown > div,
.prose {
  padding: 16px 18px !important;
}

.gr-markdown p,
.gr-markdown li,
.gr-markdown strong,
.prose p,
.prose li,
.prose strong {
  color: var(--text-main) !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
  line-height: 1.8 !important;
}

.gr-markdown h1,
.gr-markdown h2,
.gr-markdown h3,
.prose h1,
.prose h2,
.prose h3 {
  color: var(--text-main) !important;
  font-family: "Georgia", "Times New Roman", serif !important;
  font-weight: 500 !important;
}

.audio-note > div,
.quiz-help > div {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  color: var(--text-muted) !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
  font-size: 0.95rem !important;
}

/* inputs */
textarea,
input,
select,
.gr-textbox,
.gr-textbox textarea,
.gr-dropdown,
.gr-number,
.gr-textbox > label + div,
.gr-number > label + div,
.gr-dropdown > label + div,
.gradio-container .gr-input,
.gradio-container .gr-input-wrapper {
  background: #fffaf4 !important;
  border: 1.5px solid var(--line) !important;
  border-radius: var(--radius-card) !important;
  color: var(--text-main) !important;
  box-shadow: none !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

textarea:focus,
input:focus,
select:focus,
.gr-textbox:focus,
.gr-dropdown:focus,
.gr-number:focus {
  border-color: var(--olive) !important;
  box-shadow: 0 0 0 3px rgba(143,150,114,0.15) !important;
}

::placeholder {
  color: var(--text-muted) !important;
}

/* labels */
label,
.gr-form > *,
.gr-block,
.gr-box,
.gr-group,
.gr-input-label,
.gradio-container .gr-label {
  color: var(--text-main) !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
}

/* buttons */
.gradio-container button,
.gradio-container .gr-button {
  min-height: 50px !important;
  border-radius: var(--radius-card) !important;
  border: 1px solid var(--line) !important;
  background: linear-gradient(180deg, #f8eddf, #ecdcc7) !important;
  color: var(--text-main) !important;
  box-shadow: 0 10px 24px rgba(120,98,78,0.08) !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
  font-weight: 800 !important;
  transition: transform 0.18s ease, box-shadow 0.18s ease, background 0.18s ease !important;
}

.gradio-container button:hover,
.gradio-container .gr-button:hover {
  transform: translateY(-1px);
  background: #f1e4d3 !important;
  box-shadow: 0 14px 28px rgba(120,98,78,0.10) !important;
}

.gradio-container button[id*="component"],
.gradio-container .gr-button {
  letter-spacing: 0.01em;
}

/* media surfaces */
.gr-chatbot,
.gr-gallery,
.gr-image,
.gr-audio,
.gr-chatbot > div,
.gr-gallery > div,
.gr-image > div,
.gr-audio > div,
audio {
  background: var(--panel) !important;
  border: 1px solid var(--line) !important;
  border-radius: var(--radius-card) !important;
  overflow: hidden !important;
  color: var(--text-main) !important;
  box-shadow: var(--shadow-md) !important;
}

.gr-audio *,
.gr-audio label,
.gr-audio .wrap,
.gr-audio .panel,
.gr-audio .empty,
.gr-audio .orjson-host {
  background: transparent !important;
  color: var(--text-main) !important;
  border-color: var(--line) !important;
}

.gr-image *,
.gr-gallery * {
  color: var(--text-main) !important;
}

/* tabs */
.gradio-container .gr-tabs,
.gradio-container .gr-tabitem,
.gradio-container .gr-tabitem > div {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}

.gradio-container .tab-nav,
.gradio-container .gr-tab-nav {
  gap: 10px !important;
  padding-bottom: 14px !important;
  border-bottom: none !important;
}

.gradio-container .tab-nav button,
.gradio-container .gr-tab-nav button {
  padding: 10px 14px !important;
  border-radius: 10px !important;
  border: 1px solid transparent !important;
  background: rgba(255,251,246,0.6) !important;
  color: var(--text-muted) !important;
  font-family: "Inter", "Segoe UI", sans-serif !important;
  font-weight: 800 !important;
  box-shadow: var(--shadow-sm) !important;
}

.gradio-container .tab-nav button.selected,
.gradio-container .gr-tab-nav button.selected {
  background: rgba(143,150,114,0.15) !important;
  border: 1px solid rgba(143,150,114,0.22) !important;
  color: var(--olive-deep) !important;
}

/* chat */
.message,
.message-row,
.message-wrap,
.bubble,
.user,
.bot {
  border-color: rgba(224,208,191,0.88) !important;
  color: var(--text-main) !important;
}

.user .bubble,
.user {
  background: rgba(247,232,231,0.6) !important;
}

.bot .bubble,
.bot {
  background: rgba(248,241,232,0.7) !important;
}

/* sidebar markdown cleanup */
.side-card .gr-markdown > div {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 0 12px 0 !important;
}

footer {
  display: none !important;
}

@media (max-width: 980px) {
  .landing-cards {
    grid-template-columns: 1fr !important;
  }

  .hero-title {
    max-width: none;
  }
}

@media (max-width: 900px) {
  .gradio-container {
    padding: 0 14px 24px !important;
  }

  .hero-card,
  .panel-card,
  .side-card {
    padding: 22px !important;
  }

  .hero-title {
    font-size: 2.2rem;
  }

  .hero-actions {
    flex-direction: column;
  }

  .hero-link {
    width: 100%;
  }
}
"""


with gr.Blocks(
    title="Juanito Spanish Teacher",
    fill_width=True,
) as demo:
    user_id_state = gr.State(DEFAULT_USER_ID)

    with gr.Column(elem_id="app-shell"):
        with gr.Row(equal_height=True):
            with gr.Column(scale=7):
                with gr.Group(elem_classes=["hero-card"]):
                    home_html = gr.HTML()

            with gr.Column(scale=5):
                with gr.Group(elem_classes=["hero-card"]):
                    hero_image = gr.Image(
                        label="Juanito",
                        type="filepath",
                        interactive=False,
                        height=440,
                    )
                    rotate_img_btn = gr.Button("Показать другое фото Juanito")

        with gr.Row():
            with gr.Column(scale=8):
                with gr.Tabs():
                    with gr.Tab("Перевод"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Translate",
                                    "RU ↔ ES перевод с объяснением, контекстом и сохранением в словарь.",
                                )
                            )
                            translate_input = gr.Textbox(
                                label="Текст для перевода",
                                placeholder="Например: Я хочу заказать кофе. / Quiero pedir un café.",
                                lines=5,
                            )
                            with gr.Row():
                                translate_btn = gr.Button("Перевести")
                                translate_clear_btn = gr.Button("Очистить")
                            translate_output = gr.Markdown()
                            translate_audio = gr.Audio(
                                label="Произношение",
                                type="filepath",
                                interactive=False,
                            )
                            translate_audio_note = gr.Markdown(elem_classes=["audio-note"])

                    with gr.Tab("Учить"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Learn",
                                    "Карточки слов и коротких фраз по теме с произношением и повторением.",
                                )
                            )
                            learn_topic = gr.Dropdown(
                                choices=TOPIC_CHOICES,
                                value=TOPIC_CHOICES[0],
                                label="Тема",
                            )
                            with gr.Row():
                                learn_start_btn = gr.Button("Начать тему")
                                learn_next_btn = gr.Button("Следующая карточка")
                                learn_audio_btn = gr.Button("Повторить аудио")
                                learn_clear_btn = gr.Button("Очистить")
                            learn_output = gr.Markdown()
                            learn_audio = gr.Audio(
                                label="Аудио карточки",
                                type="filepath",
                                interactive=False,
                            )
                            learn_audio_note = gr.Markdown(elem_classes=["audio-note"])

                    with gr.Tab("Квиз"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Quiz",
                                    "Повторение по словам и фразам, которые уже были показаны в режиме обучения.",
                                )
                            )
                            with gr.Row():
                                quiz_next_btn = gr.Button("Следующий вопрос")
                                quiz_reset_btn = gr.Button("Сбросить раунд")
                            quiz_output = gr.Markdown()
                            quiz_audio = gr.Audio(
                                label="Произношение",
                                type="filepath",
                                interactive=False,
                            )
                            quiz_image = gr.Image(
                                label="Juanito",
                                type="filepath",
                                interactive=False,
                                height=280,
                            )
                            gr.Markdown(
                                "Можно отвечать **кнопкой** или **ввести ответ текстом**.",
                                elem_classes=["quiz-help"],
                            )
                            with gr.Row():
                                quiz_opt_a = gr.Button(visible=False)
                                quiz_opt_b = gr.Button(visible=False)
                            with gr.Row():
                                quiz_opt_c = gr.Button(visible=False)
                                quiz_opt_d = gr.Button(visible=False)
                            quiz_text_answer = gr.Textbox(
                                label="Твой ответ",
                                placeholder="Напиши перевод или правильный ответ здесь...",
                                lines=2,
                            )
                            quiz_submit_btn = gr.Button("Ответить текстом")
                            quiz_note = gr.Markdown()

                    with gr.Tab("Напоминания"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Reminders",
                                    "Личный ритм повторения слов, фраз и маленьких домашних заданий.",
                                )
                            )
                            reminder_text = gr.Textbox(
                                label="О чем напомнить",
                                placeholder="Например: повторить фразы из темы кафе",
                                lines=2,
                            )
                            with gr.Row():
                                reminder_amount = gr.Number(
                                    label="Через сколько",
                                    value=3,
                                    minimum=1,
                                    precision=0,
                                )
                                reminder_unit = gr.Dropdown(
                                    choices=list(REMINDER_UNIT_LABELS.keys()),
                                    value="Часы",
                                    label="Единица времени",
                                )
                            with gr.Row():
                                reminder_add_btn = gr.Button("Создать напоминание")
                                reminder_clear_btn = gr.Button("Очистить все")
                            reminder_status = gr.Markdown()
                            reminders_due_output = gr.Markdown()
                            reminders_list_html = gr.HTML()

                    with gr.Tab("Учитель Juanito"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Assistant",
                                    "Свободный диалог про лексику, грамматику, ошибки и примеры.",
                                )
                            )
                            assistant_chat = gr.Chatbot(label="Диалог", height=460)
                            assistant_input = gr.Textbox(
                                label="Сообщение",
                                placeholder="Спроси про слово, фразу, грамматику или попроси объяснить ошибку.",
                                lines=3,
                            )
                            with gr.Row():
                                assistant_send_btn = gr.Button("Отправить")
                                assistant_clear_btn = gr.Button("Очистить диалог")
                            assistant_audio = gr.Audio(
                                label="Аудио",
                                type="filepath",
                                interactive=False,
                            )

                    with gr.Tab("Медиа"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Media",
                                    "Галерея Juanito для бренда проекта и теплой атмосферы обучения.",
                                )
                            )
                            media_gallery = gr.Gallery(
                                label="Juanito Gallery",
                                columns=2,
                                height=460,
                                object_fit="cover",
                                preview=True,
                            )
                            media_overview = gr.HTML()

                    with gr.Tab("Статистика"):
                        with gr.Group(elem_classes=["panel-card"]):
                            gr.HTML(
                                _render_section_label(
                                    "Progress",
                                    "Панель прогресса по всем учебным режимам.",
                                )
                            )
                            stats_output_main = gr.HTML()
                            refresh_stats_btn = gr.Button("Обновить панель")

            with gr.Column(scale=4):
                with gr.Group(elem_classes=["side-card"]):
                    gr.HTML(
                        """
                        <div class="section-wrap">
                            <div class="section-kicker">Dashboard</div>
                            <p class="section-subtitle">Краткая учебная сводка по активности, словарю и повторению.</p>
                        </div>
                        """
                    )
                    stats_side = gr.HTML()

                with gr.Group(elem_classes=["side-card"]):
                    gr.HTML(
                        f"""
                        <div class="section-wrap">
                            <div class="section-kicker">О проекте</div>
                            <p class="section-subtitle">
                                Juanito Spanish Teacher — это веб-версия учебного пространства для испанского.
                                Проект также доступен в Telegram для быстрого доступа с телефона и привычного формата общения.
                            </p>
                            <div class="side-cta-wrap">
                                <a class="hero-link primary side" href="{TELEGRAM_BOT_URL}" target="_blank" rel="noopener noreferrer">
                                    Перейти в Telegram
                                </a>
                            </div>
                        </div>
                        """
                    )

    demo.load(
        fn=load_home,
        inputs=[user_id_state],
        outputs=[
            home_html,
            hero_image,
            stats_side,
            stats_output_main,
            reminders_due_output,
            reminders_list_html,
            media_gallery,
            media_overview,
        ],
    )

    rotate_img_btn.click(
        fn=rotate_image,
        outputs=[hero_image],
    )

    assistant_send_btn.click(
        fn=assistant_send,
        inputs=[assistant_input, assistant_chat],
        outputs=[assistant_chat, assistant_input, assistant_audio],
    )
    assistant_input.submit(
        fn=assistant_send,
        inputs=[assistant_input, assistant_chat],
        outputs=[assistant_chat, assistant_input, assistant_audio],
    )
    assistant_clear_btn.click(
        fn=assistant_clear,
        outputs=[assistant_chat, assistant_input, assistant_audio],
    )

    translate_btn.click(
        fn=do_translate,
        inputs=[user_id_state, translate_input],
        outputs=[
            translate_output,
            translate_audio,
            translate_audio_note,
            stats_side,
            stats_output_main,
        ],
    )
    translate_input.submit(
        fn=do_translate,
        inputs=[user_id_state, translate_input],
        outputs=[
            translate_output,
            translate_audio,
            translate_audio_note,
            stats_side,
            stats_output_main,
        ],
    )
    translate_clear_btn.click(
        fn=clear_translate,
        inputs=[user_id_state],
        outputs=[
            translate_output,
            translate_audio,
            translate_audio_note,
            stats_side,
            stats_output_main,
        ],
    )

    learn_start_btn.click(
        fn=learn_start,
        inputs=[user_id_state, learn_topic],
        outputs=[
            learn_output,
            learn_audio,
            learn_audio_note,
            stats_side,
            stats_output_main,
        ],
    )
    learn_next_btn.click(
        fn=learn_next,
        inputs=[user_id_state, learn_topic],
        outputs=[
            learn_output,
            learn_audio,
            learn_audio_note,
            stats_side,
            stats_output_main,
        ],
    )
    learn_audio_btn.click(
        fn=learn_repeat_audio,
        inputs=[user_id_state],
        outputs=[
            learn_output,
            learn_audio,
            learn_audio_note,
            stats_side,
            stats_output_main,
        ],
    )
    learn_clear_btn.click(
        fn=learn_clear,
        inputs=[user_id_state],
        outputs=[
            learn_output,
            learn_audio,
            learn_audio_note,
            stats_side,
            stats_output_main,
        ],
    )

    quiz_next_btn.click(
        fn=quiz_next,
        inputs=[user_id_state],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_reset_btn.click(
        fn=quiz_reset,
        inputs=[user_id_state],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_opt_a.click(
        fn=quiz_answer_from_option,
        inputs=[user_id_state, quiz_opt_a],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_opt_b.click(
        fn=quiz_answer_from_option,
        inputs=[user_id_state, quiz_opt_b],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_opt_c.click(
        fn=quiz_answer_from_option,
        inputs=[user_id_state, quiz_opt_c],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_opt_d.click(
        fn=quiz_answer_from_option,
        inputs=[user_id_state, quiz_opt_d],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_submit_btn.click(
        fn=quiz_answer_from_text,
        inputs=[user_id_state, quiz_text_answer],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )
    quiz_text_answer.submit(
        fn=quiz_answer_from_text,
        inputs=[user_id_state, quiz_text_answer],
        outputs=[
            quiz_output,
            quiz_audio,
            quiz_image,
            quiz_opt_a,
            quiz_opt_b,
            quiz_opt_c,
            quiz_opt_d,
            quiz_next_btn,
            quiz_text_answer,
            quiz_note,
            stats_side,
            stats_output_main,
        ],
    )

    reminder_add_btn.click(
        fn=add_reminder_action,
        inputs=[user_id_state, reminder_text, reminder_amount, reminder_unit],
        outputs=[
            reminder_status,
            reminder_text,
            stats_side,
            stats_output_main,
            reminders_due_output,
            reminders_list_html,
        ],
    )
    reminder_clear_btn.click(
        fn=clear_all_reminders,
        inputs=[user_id_state],
        outputs=[
            reminder_status,
            stats_side,
            stats_output_main,
            reminders_due_output,
            reminders_list_html,
        ],
    )

    refresh_stats_btn.click(
        fn=refresh_stats,
        inputs=[user_id_state],
        outputs=[
            stats_side,
            stats_output_main,
            reminders_due_output,
            reminders_list_html,
        ],
    )


if __name__ == "__main__":
    demo.launch(
        server_name=GRADIO_SERVER_NAME,
        server_port=GRADIO_SERVER_PORT,
        share=GRADIO_SHARE,
        css=CUSTOM_CSS,
    )