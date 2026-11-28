"""Liza's local voice yields to Telegram without changing another profile."""

import sys

import pytest

from test_liza_messages import (
    incoming, linked_liza as linked_liza, transparent_sticker as transparent_sticker,
)
from test_liza_runtime import liza_runtime as liza_runtime, liza_scene as liza_scene, scene as scene
from test_message_events import SilentEngine
from test_screen_runtime import step, visit


@pytest.fixture
def dialogue_scene(liza_scene, monkeypatch):
    for module in tuple(sys.modules.values()):
        if (module is not None and hasattr(module, "QTextToSpeech")
                and str(getattr(module, "__file__", "")).endswith("reactions.py")):
            monkeypatch.setattr(module, "QTextToSpeech", SilentEngine)
    _, pet = liza_scene
    pet.config.mute = False
    return liza_scene


def finish(pet):
    pet.speech._engine.finish()
    pet.speech._timers["linger"].timeout.emit()
    step(pet)


@pytest.mark.parametrize("position", ["idle", "seated", "dragged"])
def test_local_conversation_uses_own_name_and_preserves_physical_owner(dialogue_scene, position):
    _, pet = dialogue_scene
    if position == "seated":
        from app import screen_runtime
        visit(screen_runtime, pet)
    elif position == "dragged":
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 50)
    state, current_visit = pet.simulation.state, pet._screen_visit
    assert pet.command("liza_talk")
    step(pet)
    current = pet.speech.current
    assert current.sender_id == 0 and current.text in pet._liza_lines["talk"]
    assert pet.speech.bubble.sender_name == "Лиза"
    assert pet.speech.bubble.isVisible()
    assert pet.speech._engine.lines == [current.text]
    assert pet.simulation.state == state and pet._screen_visit is current_visit
    assert not pet.command("liza_talk"), "Local speech cannot pile up"


@pytest.mark.parametrize("event", ["hold", "throw", "slip", "land", "wall_hit", "stand_first"])
def test_engine_reactions_use_only_own_words_once(dialogue_scene, liza_runtime, event):
    _, pet = dialogue_scene
    original = next(text for text, group in liza_runtime.REACTION_EVENTS.items() if group == event)
    pet.simulation.reaction.say(original)
    pet.render(0)
    bubble, voice = pet._reaction_bubble, pet._reaction_voice
    assert bubble.sender_name == "Лиза" and bubble.page_text in pet._liza_lines[event]
    assert voice.lines == [bubble.page_text]
    assert pet.simulation.reaction.text == original
    for _ in range(5):
        pet.render(0)
    assert len(voice.lines) == 1


def test_activity_and_pet_have_own_phrases(dialogue_scene):
    _, pet = dialogue_scene
    assert pet.command("activity_read")
    step(pet)
    assert pet._reaction_bubble.page_text in pet._liza_lines["read"]
    assert pet.command("reset")
    assert pet.command("pet")
    pet.render(0)
    assert pet._reaction_bubble.page_text in pet._liza_lines["pet"]


def test_double_click_greeting_and_preview_use_liza(dialogue_scene):
    controller, pet = dialogue_scene
    pet.greet()
    step(pet)
    assert pet.speech.current.text in pet._liza_lines["greet"]
    assert pet.speech.bubble.sender_name == "Лиза"
    finish(pet)
    controller.preview_speech(pet.slot)
    assert pet.speech.current.text in pet._liza_lines["greet"]
    assert pet.speech.bubble.sender_name == "Лиза"


@pytest.mark.parametrize("sticker", [False, True])
def test_real_incoming_preempts_local_conversation_without_losing_dedup(
        linked_liza, transparent_sticker, sticker):
    controller, pet = linked_liza
    previous = incoming(10, "Уже прочитано")
    controller.receive_telegram_message(previous, pet.slot)
    finish(pet)
    assert pet.command("liza_talk")
    local = pet.speech.current
    message = incoming(11, "" if sticker else "Новое сообщение",
                       png=transparent_sticker if sticker else None)
    controller.receive_telegram_message(message, pet.slot)
    step(pet)
    assert pet.speech.current == message and pet.speech.current != local
    assert pet.speech.bubble.isVisible()
    assert not pet.speech.enqueue(previous), "Preemption must preserve Telegram seen IDs"
    assert not pet.speech._queue


def test_unknown_sender_does_not_interrupt_local_conversation(linked_liza):
    controller, pet = linked_liza
    assert pet.command("liza_talk")
    local = pet.speech.current
    controller.receive_telegram_message(incoming(sender=456), pet.slot)
    assert pet.speech.current == local


def test_duplicate_incoming_does_not_interrupt_local_conversation(linked_liza):
    controller, pet = linked_liza
    message = incoming(12)
    controller.receive_telegram_message(message, pet.slot)
    finish(pet)
    assert pet.command("liza_talk")
    local = pet.speech.current
    controller.receive_telegram_message(message, pet.slot)
    assert pet.speech.current == local


@pytest.mark.parametrize("dormant", ["paused", "hidden"])
@pytest.mark.parametrize("sticker", [False, True])
def test_telegram_preempts_suspended_local_phrase_on_resume(
        linked_liza, transparent_sticker, dormant, sticker):
    controller, pet = linked_liza
    assert pet.command("liza_talk")
    local = pet.speech.current
    if dormant == "paused":
        controller.set_paused(True)
    else:
        controller.visible = False
        step(pet)
    assert pet.speech.current is None and list(pet.speech._queue) == [local]
    message = incoming(13, "" if sticker else "Сообщение после паузы",
                       png=transparent_sticker if sticker else None)
    controller.receive_telegram_message(message, pet.slot)
    assert list(pet.speech._queue) == [message]
    if dormant == "paused":
        controller.set_paused(False)
    else:
        controller.visible = True
    step(pet)
    assert pet.speech.current == message and not pet.speech._queue
    assert pet.speech.bubble.isVisible()


def test_unlinked_sender_preserves_suspended_local_phrase(linked_liza):
    controller, pet = linked_liza
    assert pet.command("liza_talk")
    local = pet.speech.current
    controller.set_paused(True)
    controller.receive_telegram_message(incoming(sender=456), pet.slot)
    assert list(pet.speech._queue) == [local]


@pytest.mark.parametrize("blocked", ["paused", "hidden", "disabled"])
def test_local_conversation_respects_visibility_and_activation(dialogue_scene, blocked):
    controller, pet = dialogue_scene
    if blocked == "paused":
        controller.set_paused(True)
    elif blocked == "hidden":
        controller.visible = False
    else:
        assert controller.set_profile_enabled("liza", False)
    assert not pet.command("liza_talk")
    assert pet.speech.current is None


def test_loaded_phrases_do_not_read_files_during_repeated_interaction(dialogue_scene, monkeypatch):
    from pathlib import Path
    _, pet = dialogue_scene

    def unexpected_read(*args, **kwargs):
        raise AssertionError("Phrase data must be loaded outside interaction frames")

    monkeypatch.setattr(Path, "read_text", unexpected_read)
    pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 50)
    for _ in range(20):
        step(pet)
    assert pet._reaction_bubble.isVisible()


def test_nastya_keeps_original_reaction_text(dialogue_scene):
    controller, _ = dialogue_scene
    pet = controller.companions[1]
    assert pet.config.character == "version2"
    assert controller.set_profile_enabled("version2", True)
    text = "Эй! Отпусти меня!"
    pet.simulation.reaction.say(text)
    pet.render(0)
    assert pet._reaction_bubble.page_text == text
