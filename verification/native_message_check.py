"""Frozen message/event QA with real Qt presentation and silent speech signals.

The fake speech engine verifies queue and playback dispatch, not audible output.
All incoming messages and preferences here are synthetic and locally isolated.
"""

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import QObject, QLocale, QTimer, Signal
from PySide6.QtTextToSpeech import QTextToSpeech as NativeTextToSpeech
from PySide6.QtWidgets import QApplication

from app.character_profiles import LegacyConfig, coerce_config
from app.config import save_config
from app.messages import IncomingMessage
from app.models import State
from app.monitor_topology import read_monitors
from app.pet_controller import PetController
import app.pet_controller as controller_module
import app.screen_runtime as runtime
import app.speech as speech_module


application = QApplication.instance() or QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
report = Path(os.environ['BABBY_MESSAGES_CHECK_REPORT'])
result = {'ok': False, 'frozen': bool(getattr(sys, 'frozen', False)),
          'speech_backend': 'silent Qt test engine; audible output not tested'}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


class SilentVoice:
    def name(self):
        return 'Silent QA voice'

    def locale(self):
        return QLocale('ru_RU')


class SilentEngine(QObject):
    stateChanged = Signal(object)
    errorOccurred = Signal(object, str)
    State = NativeTextToSpeech.State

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
        self.finish()


class FakeProvider:
    def __init__(self, records):
        self.records = records

    def request_controls(self, owner_ids=()):
        pass

    def poll(self, monitors):
        return tuple(self.records)

    def close(self):
        pass


def advance(pet, cursor, ticks=15):
    for _ in range(ticks):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)


def reset_pet(pet, area):
    runtime._clear(pet, falling=False)
    sim = pet.simulation
    sim._interrupt()
    sim.reaction.motion = None
    sim.reaction.landed = False
    sim.reaction.text = ''
    sim.reaction.complaint_age = 100
    sim.reaction.impact_age = 1
    sim.girl.x, sim.girl.y = area.left + 90, sim.bounds.bottom
    sim.girl.vx = sim.girl.vy = 0
    sim._set(State.IDLE, 10000)
    sim.director.remaining = sim.director.look_remaining = 10000
    pet._screen_next_visit = 10000
    pet._deferred_command = None
    pet.pose.reset()
    pet.speech.clear()
    pet.speech.suspend(False)
    pet.speech._engine.lines.clear()
    pet.speech._engine.stops = 0
    pet._reaction_voice.stop()
    pet._reaction_voice.lines.clear()
    pet._reaction_voice.stops = 0
    pet._reaction_message_priority = False
    bubble = getattr(pet, '_reaction_bubble', None)
    if bubble is not None:
        bubble.hide()


def receive(controller, pet, number):
    message = IncomingMessage(123, f'Synthetic native QA message {number}', number)
    controller.receive_telegram_message(message, pet.slot)
    return message


def presented(pet, incoming):
    require(pet.speech.current == incoming and pet.speech.speaking,
            'Incoming message did not enter the speaking state')
    require(pet.speech._engine.lines[-1:] == [incoming.text],
            'Incoming message was not dispatched to the speech engine')
    bubble = pet.speech.bubble
    require(bubble.isVisible(), 'Message bubble is not visible')
    require(all(math.isfinite(value) for value in
                (bubble.x(), bubble.y(), bubble.width(), bubble.height())),
            'Message bubble has invalid native geometry')


def seat_case(controller, pet, area, cursor, surface, x, manual, number):
    reset_pet(pet, area)
    sim = pet.simulation
    if manual:
        pet.begin_drag(sim.girl.x, sim.girl.y - 60)
        pet.drag_to(x, surface.y + 15)
        sim.reaction.last_motion = 0
        sim.cursor.velocity = (0, 0)
        sim.end_drag()
    else:
        half, above, below, contact = runtime._dimensions(pet)
        require(controller.screen_world.reserve(runtime._actor_id(pet), surface.id, x, half,
                                                contact_halfwidth=contact, above=above, below=below),
                'Autonomous message QA could not reserve its seat')
        runtime._seat(pet, surface, x)
    current = pet._screen_visit
    require(current is not None and current.seated and current.manual == manual,
            'Message QA did not establish the requested seat')
    before = current.age
    anchor = sim.girl.x, sim.girl.y
    reservation = controller.screen_world.reservation(runtime._actor_id(pet))
    incoming = receive(controller, pet, number)
    advance(pet, cursor)
    presented(pet, incoming)
    require(pet._screen_visit is current and current.seated and current.age > before,
            'Incoming speech interrupted the seated visit or its clock')
    require((sim.girl.x, sim.girl.y) == anchor
            and controller.screen_world.reservation(runtime._actor_id(pet)) == reservation,
            'Incoming speech detached the character from its support')
    window = pet.windows[id(sim.girl)]
    cx, cy = pet._screen_poses.contact(current.age, pet.config.scale, sim.girl.facing)
    require(abs(window.x() + cx - current.attachment.last_x) <= 1.01
            and abs(window.y() + cy - current.attachment.last_y) <= 1.01,
            'Speaking replaced the authored seat pose')
    require(pet.speech._engine.lines == [incoming.text], 'Seated speech restarted')


def scenarios(monitors, preferences):
    monitor = next((item for item in monitors if item.primary), monitors[0])
    area = monitor.work_area
    width = min(500, area.width - 180)
    require(area.height > 400 and width > 250, 'Display too small for message QA')
    left = area.left + (area.width - width) / 2
    top = area.top + min(230, area.height * .45)
    rect = [left, top, left + width, min(area.bottom - 10, top + 200)]
    x = left + width / 2
    records = [dict(id='messages-qa-window', owner='messages-qa-owner', monitor=monitor.key,
                    rect=rect, owner_rect=rect, z=0, kind='window')]
    selected = coerce_config(LegacyConfig(dual_enabled=True, speech_enabled=True,
                                          second_speech_enabled=True))
    for identity in ('classic', 'version2'):
        selected.set_profile(identity, {'monitor_id': monitor.key, 'scale': 1,
                                        'speech_enabled': True, 'mute': False,
                                        'telegram_enabled': True, 'telegram_sender_id': 123}, enabled=True)
    old_factory, old_save = runtime.make_provider, controller_module.save_config
    old_engine = speech_module.QTextToSpeech
    runtime.make_provider = lambda: FakeProvider(records)
    controller_module.save_config = lambda config: save_config(config, preferences)
    speech_module.QTextToSpeech = SilentEngine
    controller = None
    try:
        controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
        controller.timer.stop()
        controller._screen_timer.stop()
        for pet in controller.companions.values():
            pet._reaction_voice = SilentEngine(controller)
            require(isinstance(pet.speech._engine, SilentEngine), 'Real TTS engine escaped QA isolation')
            reset_pet(pet, area)
        pet = controller.companions[controller.config.positions.index('version2')]
        classic = controller.companions[controller.config.positions.index('classic')]
        cursor = area.right - 2, area.top + 2
        runtime.refresh(controller)
        surface = controller.screen_world.get('messages-qa-window')
        require(surface is not None, 'Synthetic support was not published')
        seat_case(controller, pet, area, cursor, surface, x, False, 1)
        seat_case(controller, pet, area, cursor, surface, x, True, 2)
        result['seated'] = {'manual': True, 'autonomous': True, 'support_and_pose_retained': True,
                            'visit_clock_continues': True, 'native_bubble_visible': True}

        reset_pet(pet, area)
        require(pet.command('activity_phone'), 'Authored phone activity was rejected')
        # Finish the ordinary get-up transition before observing the authored
        # activity; changing motion owners during that transition is expected.
        advance(pet, cursor, 72)
        motion = pet.simulation.reaction.motion
        require(motion is not None, 'Phone activity did not establish its motion')
        before = motion.age
        incoming = receive(controller, pet, 3)
        advance(pet, cursor)
        presented(pet, incoming)
        require(pet.simulation.reaction.motion is motion and motion.age > before,
                'Incoming speech cancelled or froze the authored activity')
        require(pet.players[id(pet.simulation.girl)].name == pet.simulation.girl.animation,
                'Incoming message stole the authored activity pose')
        result['authored_activity'] = True

        for index, falling in enumerate((False, True), 4):
            reset_pet(pet, area)
            sim = pet.simulation
            pet.begin_drag(sim.girl.x, sim.girl.y - 60)
            pet.drag_to(area.left + 85, area.top + 100)
            advance(pet, cursor, 20)
            voice = pet._reaction_voice
            require(voice.lines, 'Hold did not establish a synthetic complaint voice')
            complaints, stops = list(voice.lines), voice.stops
            if falling:
                # Model releasing a stationary hold, independently of the
                # wall-clock speed at which this native QA runs.
                sim.reaction.last_motion = 0
                sim.cursor.velocity = (0, 0)
                sim.end_drag()
                require(sim.state == State.FALL, 'Fall QA unexpectedly landed on a support')
            before = sim.girl.y
            incoming = receive(controller, pet, index)
            advance(pet, cursor, 10)
            presented(pet, incoming)
            require(voice.stops > stops and voice.lines == complaints,
                    'Complaint voice overlapped incoming speech')
            require(not pet._reaction_bubble.isVisible(), 'Complaint bubble obscured the message')
            require(sim.girl.y > before if falling else
                    sim.state == State.DRAGGED and sim.girl.y == before,
                    'Incoming speech interrupted hold/fall physics')
            require(pet.speech._engine.lines == [incoming.text], 'Physical event restarted incoming speech')
        result['hold_and_fall'] = {'physics_continue': True, 'complaint_yields': True}

        seat_case(controller, pet, area, cursor, surface, x, True, 6)
        first = pet.speech.current
        second = receive(controller, pet, 7)
        advance(pet, cursor)
        require(pet.speech.current is first and list(pet.speech._queue) == [second],
                'Second message bypassed FIFO order')
        pet.speech._engine.finish()
        require('linger' in pet.speech._timers, 'Speech Ready did not schedule the normal completion timer')
        pet.speech._timers['linger'].timeout.emit()
        advance(pet, cursor)
        presented(pet, second)
        require(pet.speech._engine.lines == [first.text, second.text], 'FIFO playback repeated or lost a message')
        result['fifo'] = {'messages': 2, 'no_restarts': True, 'ready_and_linger_used': True}

        for number, suspended in enumerate(('paused', 'hidden'), 8):
            reset_pet(pet, area)
            if suspended == 'paused':
                controller.set_paused(True)
            else:
                controller.visible = False
            advance(pet, cursor, 2)
            incoming = receive(controller, pet, number)
            advance(pet, cursor, 10)
            require(pet.speech.current is None and list(pet.speech._queue) == [incoming]
                    and not pet.speech._engine.lines and not pet.speech.bubble.isVisible(),
                    f'{suspended} controller read an incoming message')
            if suspended == 'paused':
                controller.set_paused(False)
            else:
                controller.visible = True
            advance(pet, cursor, 10)
            presented(pet, incoming)

        reset_pet(classic, area)
        sim = classic.simulation
        classic.begin_drag(sim.girl.x, sim.girl.y - 60)
        classic.drag_to(area.left + 85, area.top + 100)
        advance(classic, cursor, 20)
        incoming = receive(controller, classic, 10)
        advance(classic, cursor, 10)
        require(classic.speech.current is None and list(classic.speech._queue) == [incoming]
                and not classic.speech._engine.lines,
                'Classic physical-event speech policy changed')
        result['classic_legacy_waits'] = True

        reset_pet(pet, area)
        controller.receive_telegram_message(IncomingMessage(999, 'Filtered synthetic message', 11), pet.slot)
        require(pet.speech.current is None and not pet.speech._queue, 'Sender filter was bypassed')
        require(controller.set_profile_enabled('version2', False), 'Cannot disable QA profile')
        receive(controller, pet, 12)
        advance(pet, cursor, 10)
        require(pet.speech.current is None and not pet.speech._queue and not pet.speech._engine.lines,
                'Disabled profile accepted or read an incoming message')
        require(not pet.speech.bubble.isVisible(), 'Disabled profile retained its message bubble')
        result['restrictions'] = {'paused': True, 'hidden': True, 'disabled_profile': True,
                                  'sender_filter': True, 'real_receive_path': True}
        require(controller.telegram_hub is None, 'QA started a Telegram connection')
    finally:
        if controller is not None:
            controller.quit()
        runtime.make_provider, controller_module.save_config = old_factory, old_save
        speech_module.QTextToSpeech = old_engine


def verify():
    started = time.monotonic()
    try:
        report.parent.mkdir(parents=True, exist_ok=True)
        monitors = read_monitors()
        require(monitors, 'No actual monitor available')
        with tempfile.TemporaryDirectory(prefix='babby-message-preferences-') as temporary:
            scenarios(monitors, Path(temporary) / 'config.json')
        result['preferences_redirected'] = True
        result['ok'] = True
    except Exception as error:
        result['error'] = repr(error)
        result['traceback'] = traceback.format_exc()
    finally:
        result['elapsed_seconds'] = round(time.monotonic() - started, 3)
        report.write_text(json.dumps(result, indent=2), encoding='utf-8')
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result['ok'] else 1)
