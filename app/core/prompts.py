"""Построение приветствия и системного промпта (русский диалог).

Единая логика для OpenAI Realtime и MockVoiceEngine: какие поля известны,
какие вопросы задавать. Ключевое правило продукта: агент начинает разговор
контекстно и НИКОГДА не переспрашивает то, что уже известно из переписки.
"""
from __future__ import annotations

from typing import Any

from .models import AgentConfig, LeadContext, Question

RECORDING_NOTICE = "Для качества обслуживания разговор может записываться. "

SOURCE_HUMAN = {
    "avito": "на Авито",
    "telegram": "в Телеграме",
    "whatsapp": "в Вотсапе",
    "vk": "во ВКонтакте",
    "site": "на нашем сайте",
}


def source_phrase(source: str) -> str:
    return SOURCE_HUMAN.get((source or "").lower(), f"в канале «{source}»" if source else "")


def field_known(context: LeadContext, field_name: str) -> bool:
    value = (context.known_fields or {}).get(field_name)
    return value not in (None, "", [], {})


def questions_to_ask(agent: AgentConfig, context: LeadContext) -> list[Question]:
    """Вопросы агента за вычетом уже известных полей (known_fields)."""
    return [q for q in agent.questions if not field_known(context, q.field)]


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # незаполненный плейсхолдер не роняет format
        return ""


def build_greeting(agent: AgentConfig, context: LeadContext) -> str:
    """Персонализированное приветствие: имя + источник + услуга (+ уведомление о записи)."""
    notice = RECORDING_NOTICE if agent.recording_notice_enabled else ""
    greeting = agent.greeting_template.format_map(_SafeDict(
        name=context.name or "Добрый день",
        agent_name=agent.name,
        company=agent.company,
        service=context.service,
        source_phrase=source_phrase(context.source),
        recording_notice=notice,
    ))
    return " ".join(greeting.split())


def build_system_prompt(agent: AgentConfig, context: LeadContext) -> str:
    """Системный промпт для голосового движка (по-русски, раздел 9 ТЗ)."""
    known_lines = [f"- {k}: {v}" for k, v in (context.known_fields or {}).items()]
    ask = questions_to_ask(agent, context)
    ask_lines = [f"{i + 1}. {q.text} (поле: {q.field})" for i, q in enumerate(ask)]
    required = ", ".join(agent.required_fields)

    parts: list[str] = [
        f"# Роль\n{agent.system_instruction}",
        f"Тебя зовут {agent.name}, ты звонишь от компании «{agent.company}».",
        f"# Цель звонка\n{agent.call_goal}",
        "# Контекст лида (из переписки текстового агента)",
        f"Имя: {context.name or 'неизвестно'}",
        f"Источник: {context.source or 'неизвестно'}",
        f"Услуга/тема обращения: {context.service or 'неизвестно'}",
    ]
    if context.conversation_summary:
        parts.append(f"Резюме переписки: {context.conversation_summary}")
    if context.last_message:
        parts.append(f"Последнее сообщение клиента: «{context.last_message}»")
    if known_lines:
        parts.append("Уже известно (known_fields):\n" + "\n".join(known_lines))
    parts += [
        "# Жёсткие правила",
        "- Говори ТОЛЬКО по-русски, короткими фразами, один вопрос за раз.",
        "- НИКОГДА не переспрашивай то, что уже есть в known_fields или контексте.",
        "- Начни разговор с персонализированного приветствия: имя, источник, услуга.",
        ("- В приветствии обязательно предупреди: «разговор может записываться»."
         if agent.recording_notice_enabled else
         "- НЕ упоминай запись разговора."),
        "- Если клиент перебивает — немедленно замолчи и выслушай.",
        "- Не выдумывай факты о компании и ценах.",
        "# Вопросы, которые нужно задать (недостающие поля)",
        "\n".join(ask_lines) if ask_lines else "Все поля уже известны — сразу уточни итог и заверши.",
        "# Завершение",
        f"Перед завершением ОБЯЗАТЕЛЬНО вызови инструмент save_call_result, "
        f"заполнив поля: {required}. Известные поля перенеси из known_fields без изменений. "
        "Затем вежливо попрощайся и вызови инструмент hangup.",
    ]
    return "\n\n".join(parts)
