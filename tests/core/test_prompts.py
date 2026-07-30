"""M2: контекстное приветствие, уведомление о записи, фильтрация known_fields."""
from app.core.models import LeadContext, default_agent
from app.core.prompts import (RECORDING_NOTICE, build_greeting,
                              build_system_prompt, questions_to_ask)
from app.core.simclient import acceptance_context


def _context() -> LeadContext:
    return LeadContext.from_dict(acceptance_context())


def test_greeting_is_personalized():
    greeting = build_greeting(default_agent(), _context())
    assert "Александр" in greeting
    assert "продвижение мебельного производства" in greeting
    assert "Авито" in greeting


def test_greeting_contains_recording_notice_when_enabled():
    agent = default_agent()
    agent.recording_notice_enabled = True
    assert "записываться" in build_greeting(agent, _context())


def test_greeting_without_recording_notice_when_disabled():
    agent = default_agent()
    agent.recording_notice_enabled = False
    assert "записываться" not in build_greeting(agent, _context())


def test_questions_skip_known_fields():
    fields = [q.field for q in questions_to_ask(default_agent(), _context())]
    assert "city" not in fields and "business_area" not in fields
    assert "need" in fields and "budget" in fields


def test_all_questions_asked_when_nothing_known():
    context = LeadContext(name="Иван", source="site", service="реклама")
    agent = default_agent()
    assert len(questions_to_ask(agent, context)) == len(agent.questions)


def test_system_prompt_mentions_rules_and_tool():
    prompt = build_system_prompt(default_agent(), _context())
    assert "save_call_result" in prompt
    assert "known_fields" in prompt
    assert "Москва" in prompt        # известные факты перечислены
    assert "по-русски" in prompt      # русский диалог (раздел 9)
    assert RECORDING_NOTICE.strip().rstrip(".") not in ("",)
