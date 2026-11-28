"""Liza receives her own Telegram chat through the shared text/sticker UI."""

import sys

import pytest
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from test_liza_runtime import (
    liza_runtime as liza_runtime,
    liza_scene as liza_scene,
    scene as scene,
)
from test_message_events import SilentEngine, assert_presented
from test_mouse_hold import State
from test_quick_reply import click
from test_screen_runtime import step, visit


@pytest.fixture
def linked_liza(liza_runtime, request, monkeypatch):
    # The archive can import reaction hooks under either name. Patch before
    # constructing the controller so these checks never start an audio backend.
    for module in tuple(sys.modules.values()):
        if (module is not None and hasattr(module, "QTextToSpeech")
                and str(getattr(module, "__file__", "")).endswith("reactions.py")):
            monkeypatch.setattr(module, "QTextToSpeech", SilentEngine)
    controller, pet = request.getfixturevalue("liza_scene")
    from app.character_profiles import coerce_config

    selected = coerce_config(controller.config)
    selected.set_profile("liza", {
        "telegram_enabled": True, "telegram_sender_id": 123,
        "telegram_sender_name": "Тестовый собеседник",
        "speech_enabled": True,
    })
    # The fixture constructs with telegram_autostart=False and no hub. Applying
    # the settings therefore cannot open a browser or access Telegram.
    assert controller.telegram_hub is None and not controller.telegram_autostart
    assert controller.update_config(selected)
    assert isinstance(pet.speech._engine, SilentEngine)
    assert controller.telegram_hub is None
    return controller, pet


@pytest.fixture
def transparent_sticker():
    image = QImage(32, 24, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    for y in range(7, 17):
        for x in range(8, 24):
            image.setPixelColor(x, y, QColor("#dc3545"))
    encoded = QByteArray()
    buffer = QBuffer(encoded)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(encoded)


def incoming(number=1, text="Сообщение для Лизы", *, sender=123, png=None):
    from app.messages import IncomingMessage

    return IncomingMessage(sender, text, number, sticker_png=png)


def receive(controller, pet, message):
    controller.receive_telegram_message(message, pet.slot)
    step(pet)


def test_liza_telegram_text_uses_linked_sender_and_voice(linked_liza):
    controller, pet = linked_liza
    message = incoming()
    receive(controller, pet, message)
    assert_presented(pet, message)
    assert pet.speech.bubble.sender_name == "Тестовый собеседник"
    assert pet.speech.bubble.page_text == message.text


@pytest.mark.parametrize("position", ["idle", "seated", "dragged"])
def test_liza_telegram_sticker_preserves_alpha_and_current_pose(
        linked_liza, transparent_sticker, position):
    controller, pet = linked_liza
    if position == "seated":
        from app import screen_runtime

        visit(screen_runtime, pet)
    elif position == "dragged":
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 50)
    current_visit = pet._screen_visit
    message = incoming(text="", png=transparent_sticker)
    receive(controller, pet, message)
    assert pet.speech.current == message
    assert pet.speech.bubble.isVisible()
    image = pet.speech.bubble._sticker_pixmap.toImage()
    assert not image.isNull() and image.hasAlphaChannel()
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(image.width() // 2, image.height() // 2).alpha() == 255
    assert not pet.speech.speaking and not pet.speech._engine.lines
    assert "sticker" in pet.speech._timers
    if position == "seated":
        assert pet._screen_visit is current_visit and current_visit.seated
    elif position == "dragged":
        assert pet.simulation.state == State.DRAGGED


def test_liza_telegram_text_sticker_text_fifo_and_deduplication(
        linked_liza, transparent_sticker):
    controller, pet = linked_liza
    first, sticker, last = (
        incoming(1, "Первое сообщение"),
        incoming(2, "", png=transparent_sticker),
        incoming(3, "Последнее сообщение"),
    )
    for message in (first, sticker, sticker, last):
        controller.receive_telegram_message(message, pet.slot)
    assert pet.speech.current == first
    assert list(pet.speech._queue) == [sticker, last]
    pet.speech._engine.finish()
    pet.speech._timers["linger"].timeout.emit()
    step(pet)
    assert pet.speech.current == sticker
    assert pet.speech._engine.lines == [first.text]
    assert pet.speech.bubble.isVisible()
    pet.speech._timers["sticker"].timeout.emit()
    step(pet)
    assert_presented(pet, last)
    assert pet.speech._engine.lines == [first.text, last.text]
    assert not pet.speech._queue


@pytest.mark.parametrize("blocked", ["wrong_sender", "telegram_off", "profile_off"])
def test_liza_telegram_rejects_unlinked_or_disabled_delivery(linked_liza, blocked):
    controller, pet = linked_liza
    from app.character_profiles import coerce_config

    message = incoming(sender=456 if blocked == "wrong_sender" else 123)
    if blocked != "wrong_sender":
        selected = coerce_config(controller.config)
        selected.set_profile("liza", {"telegram_enabled": blocked != "telegram_off"},
                             enabled=blocked != "profile_off")
        assert controller.update_config(selected)
    receive(controller, pet, message)
    assert pet.speech.current is None and not pet.speech._queue
    assert not pet.speech._engine.lines and not pet.speech.bubble.isVisible()


def test_liza_short_click_opens_her_own_reply_without_sending(linked_liza):
    controller, pet = linked_liza
    before = pet.simulation.state, pet.simulation.girl.x, pet.simulation.girl.y
    popup = click(pet)
    assert popup.pet is pet and popup.isVisible()
    assert popup.peer == 123 and "Тестовый собеседник" in popup.recipient.text()
    assert popup.input.isEnabled() and popup.send_button.isEnabled()
    assert not popup.busy and not popup.submitted
    assert controller.telegram_hub is None
    assert (pet.simulation.state, pet.simulation.girl.x, pet.simulation.girl.y) == before
