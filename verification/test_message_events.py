"""Incoming messages share Nastya's event/seat without stealing its body pose."""

import sys

import pytest
from PySide6.QtCore import QObject, QLocale, Signal
from PySide6.QtTextToSpeech import QTextToSpeech

from test_mouse_hold import State
from test_reactions import install_reactions as install_reactions
from test_screen_runtime import runtime, scene as scene, step, visit


class SilentVoice:
    def name(self):
        return 'Silent test voice'

    def locale(self):
        return QLocale('ru_RU')


class SilentEngine(QObject):
    """Real Qt signals and synchronous speech states, with no audio backend."""

    stateChanged = Signal(object)
    errorOccurred = Signal(object, str)
    State = QTextToSpeech.State

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines = []
        self.stops = 0
        self.current_state = self.State.Ready

    def availableVoices(self):
        return [SilentVoice()]

    def availableLocales(self):
        return [QLocale('ru_RU')]

    def locale(self):
        return QLocale('ru_RU')

    def setLocale(self, value):
        pass

    def setVoice(self, value):
        pass

    def setVolume(self, value):
        self.volume = value

    def setRate(self, value):
        self.rate = value

    def state(self):
        return self.current_state

    def say(self, text):
        self.lines.append(text)
        self.current_state = self.State.Speaking
        self.stateChanged.emit(self.current_state)

    def finish(self):
        self.current_state = self.State.Ready
        self.stateChanged.emit(self.current_state)

    def stop(self):
        self.stops += 1
        self.current_state = self.State.Ready
        self.stateChanged.emit(self.current_state)


@pytest.fixture
def message_scene(monkeypatch, request, install_reactions):
    # Load all hooks before replacing their engines, and replace them BEFORE
    # controller construction. This also covers either reaction import alias
    # used by the wider verification suite.
    runtime()
    import app.speech as speech
    monkeypatch.setattr(speech, 'QTextToSpeech', SilentEngine)
    for module in tuple(sys.modules.values()):
        if (module is not None and hasattr(module, 'QTextToSpeech')
                and str(getattr(module, '__file__', '')).endswith('reactions.py')):
            monkeypatch.setattr(module, 'QTextToSpeech', SilentEngine)
    selected = request.getfixturevalue('scene')
    _, controller, _, _, _ = selected
    for pet in controller.companions.values():
        pet.config.speech_enabled = True
        pet.config.mute = False
        pet.speech.apply_config(pet.config)
        assert isinstance(pet.speech._engine, SilentEngine)
    return selected


def advance(pet, seconds=.25):
    for _ in range(round(seconds * 60)):
        step(pet)


def message(number=1):
    from app.messages import IncomingMessage
    return IncomingMessage(123, f'Incoming message {number}', number)


def assert_presented(pet, incoming):
    assert pet.speech.current == incoming
    assert pet.speech.speaking
    assert pet.speech.bubble.isVisible()
    assert pet.speech._engine.lines[-1] == incoming.text


def seat(selected, manual):
    module, controller, _, _, _ = selected
    pet = controller.companions[1]
    if manual:
        sim = pet.simulation
        pet.begin_drag(sim.girl.x, sim.girl.y - 60)
        pet.drag_to(400, 235)
        sim.reaction.last_motion = 0
        sim.cursor.velocity = (0, 0)
        sim.end_drag()
        assert pet._screen_visit is not None and pet._screen_visit.manual
    else:
        visit(module, pet)
    advance(pet, .1)
    assert pet._screen_visit.seated
    return pet


@pytest.mark.parametrize('command', ['activity_phone', 'activity_sit'])
def test_message_during_authored_activity_keeps_motion_and_speaks(message_scene, command):
    _, controller, _, _, _ = message_scene
    pet = controller.companions[1]
    sim = pet.simulation
    assert pet.command(command)
    advance(pet, 1.2)
    motion = sim.reaction.motion
    before = motion.age
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet)
    assert_presented(pet, incoming)
    assert sim.reaction.motion is motion
    assert motion.age > before
    assert pet.players[id(sim.girl)].name == sim.girl.animation
    assert pet.speech._engine.lines == [incoming.text]


@pytest.mark.parametrize('command', ['broom', 'guards'])
def test_legacy_scene_survives_incoming_message_without_losing_its_actors(message_scene, command):
    _, controller, _, _, _ = message_scene
    pet = controller.companions[1]
    sim = pet.simulation
    sim.has_broom = True
    assert pet.command(command)
    advance(pet, .2)
    current_scene = sim.scene
    assert current_scene is not None
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .2)
    assert_presented(pet, incoming)
    assert sim.scene is current_scene
    assert sim.scene['name'] == command
    assert pet.speech._engine.lines == [incoming.text]


@pytest.mark.parametrize('manual', [False, True])
def test_message_while_seated_keeps_support_and_dangling_leg_cycle(message_scene, manual):
    module, controller, _, _, _ = message_scene
    pet = seat(message_scene, manual)
    current = pet._screen_visit
    before = current.age
    anchor = pet.simulation.girl.x, pet.simulation.girl.y
    reservation = controller.screen_world.reservation(module._actor_id(pet))
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet)
    assert_presented(pet, incoming)
    assert pet._screen_visit is current and current.seated
    assert current.age > before
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == anchor
    assert controller.screen_world.reservation(module._actor_id(pet)) == reservation
    assert pet.speech._engine.lines == [incoming.text]


@pytest.mark.parametrize('falling', [False, True])
def test_incoming_speech_has_priority_over_complaints_without_stopping_physics(message_scene, falling):
    _, controller, _, _, _ = message_scene
    pet = controller.companions[1]
    sim = pet.simulation
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(100, 80)
    advance(pet, .3)
    assert pet._reaction_voice.lines
    reaction_voice = pet._reaction_voice
    spoken_before = list(reaction_voice.lines)
    if falling:
        sim.end_drag()
        assert sim.state == State.FALL
    before = sim.girl.y
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .15)
    assert_presented(pet, incoming)
    assert not pet._reaction_bubble.isVisible()
    assert reaction_voice.stops > 0
    assert reaction_voice.lines == spoken_before
    if falling:
        assert sim.girl.y > before
    else:
        assert sim.state == State.DRAGGED and sim.girl.y == before
    for _ in range(10):
        pet.render(0)
    assert pet.speech._engine.lines == [incoming.text]


@pytest.mark.parametrize('seated', [False, True])
def test_multiple_messages_remain_fifo_and_do_not_restart_between_ticks(message_scene, seated):
    _, controller, _, _, _ = message_scene
    if seated:
        pet = seat(message_scene, True)
    else:
        pet = controller.companions[1]
        assert pet.command('activity_phone')
        advance(pet, .6)
    incoming = [message(index) for index in range(1, 4)]
    for item in incoming:
        assert pet.speech.enqueue(item)
    assert not pet.speech.enqueue(incoming[1])
    for index, item in enumerate(incoming):
        advance(pet, .1)
        assert_presented(pet, item)
        assert list(pet.speech._queue) == incoming[index + 1:]
        pet.speech._engine.finish()
        # Trigger the actual generation-guarded Qt timer callback without a
        # wall-clock sleep. No direct manipulation of current/the queue.
        pet.speech._timers['linger'].timeout.emit()
    assert pet.speech.current is None and not pet.speech._queue
    assert pet.speech._engine.lines == [item.text for item in incoming]


@pytest.mark.parametrize('suspended', ['paused', 'hidden'])
def test_controller_suspension_keeps_event_message_queued_until_resumed(message_scene, suspended):
    _, controller, _, _, _ = message_scene
    pet = seat(message_scene, True)
    if suspended == 'paused':
        controller.set_paused(True)
    else:
        controller.visible = False
    advance(pet, .05)
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .1)
    assert pet.speech.current is None
    assert list(pet.speech._queue) == [incoming]
    assert not pet.speech._engine.lines
    assert not pet.speech.bubble.isVisible()
    if suspended == 'paused':
        controller.set_paused(False)
    else:
        controller.visible = True
    advance(pet, .1)
    assert_presented(pet, incoming)


def test_speech_disabled_remains_text_only_during_event(message_scene):
    _, controller, _, _, _ = message_scene
    pet = controller.companions[1]
    pet.config.speech_enabled = False
    pet.speech.apply_config(pet.config)
    assert pet.command('activity_phone')
    advance(pet, .6)
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .1)
    assert pet.speech.current == incoming
    assert pet.speech.bubble.isVisible()
    assert not pet.speech.speaking and not pet.speech._engine.lines


def test_muting_action_sounds_does_not_disable_incoming_message_speech(message_scene):
    _, controller, _, _, _ = message_scene
    pet = seat(message_scene, True)
    pet.config.mute = True
    pet.speech.apply_config(pet.config)
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .1)
    assert_presented(pet, incoming)
    assert pet.config.mute and pet.speech.config.mute
    assert pet.speech._engine.lines == [incoming.text]


def test_disabled_profile_does_not_accept_messages(message_scene):
    from app.character_profiles import coerce_config

    _, controller, _, _, _ = message_scene
    pet = controller.companions[1]
    selected = coerce_config(controller.config)
    selected.set_profile('version2', {'telegram_enabled': True, 'telegram_sender_id': 123})
    assert controller.update_config(selected)
    assert controller.config.for_slot(1).telegram_enabled
    assert controller.config.for_slot(1).telegram_sender_id == message().sender_id
    assert controller.set_profile_enabled('version2', False)
    controller.receive_telegram_message(message(), 1)
    assert pet.speech.current is None and not pet.speech._queue
    assert not pet.speech._engine.lines and not pet.speech.bubble.isVisible()


def test_classic_still_defers_incoming_messages_during_physical_event(message_scene):
    _, controller, _, _, _ = message_scene
    pet = controller.companions[0]
    sim = pet.simulation
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(100, 80)
    advance(pet, .3)
    incoming = message()
    assert pet.speech.enqueue(incoming)
    advance(pet, .1)
    assert pet.speech.current is None
    assert list(pet.speech._queue) == [incoming]
    assert not pet.speech._engine.lines
    assert pet._reaction_bubble.isVisible()
