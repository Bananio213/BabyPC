"""Interaction regressions against the executable's modules and shipped artwork."""

import hashlib
import importlib.util
import sys

import pytest
from PySide6.QtGui import QImage

from test_mouse_hold import (
    CharacterLoader,
    Config,
    PetController,
    QApplication,
    ROOT,
    State,
)


@pytest.fixture(scope="session", autouse=True)
def install_reactions():
    if "reaction_extension" in sys.modules:
        return sys.modules["reaction_extension"]
    path = ROOT / "app" / "reactions.py"
    spec = importlib.util.spec_from_file_location("reaction_extension", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.install()
    from app.simulation import Simulation

    installed_update = Simulation.update
    module.install()
    assert Simulation.update is installed_update, (
        "Installing twice must not wrap clocks twice"
    )
    return module


@pytest.fixture(params=["classic", "version2"])
def companion(request):
    application = QApplication.instance() or QApplication([])
    controller = PetController(
        Config(character=request.param, speech_enabled=False),
        tray_enabled=False,
        telegram_autostart=False,
        seed=42,
    )
    controller.timer.stop()
    pet = controller.companions[0]
    try:
        yield controller, pet
    finally:
        controller.quit()
        application.processEvents()


def advance(pet, seconds, cursor):
    for _ in range(round(seconds * 60)):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)


def pick_up(pet):
    girl = pet.simulation.girl
    cursor = (girl.x, girl.y - 60)
    pet.begin_drag(*cursor)
    cursor = (cursor[0], cursor[1] - 280)
    pet.drag_to(*cursor)
    pet.render(0)
    return cursor


def pixels(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(image.bits().tobytes()).hexdigest()


def reaction_clock(reaction):
    return (
        reaction.angle,
        reaction.impact_age,
        reaction.complaint_age,
        reaction.serial,
    )


def reach_wall(pet, command):
    sim = pet.simulation
    assert sim.command(command)
    cursor = (sim.bounds.right / 2, sim.bounds.bottom / 2)
    for _ in range(60 * 30):
        if sim.reaction.motion is None:
            return cursor
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
    pytest.fail("The wall approach must complete before testing the sliding phase")


@pytest.mark.parametrize(
    "command, state, facing",
    [("cling_left", State.CLING_LEFT, -1), ("cling_right", State.CLING_RIGHT, 1)],
)
def test_wall_slide_animates_worry_then_falls_and_lands(
    companion, command, state, facing
):
    _, pet = companion
    sim = pet.simulation
    cursor = reach_wall(pet, command)
    origin_x, origin_y = sim.girl.x, sim.girl.y
    slide_frames, directions, worries = set(), set(), set()
    for _ in range(210):
        previous_y = sim.girl.y
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        assert sim.state == state
        assert sim.girl.x == origin_x, "Sliding must stay against the chosen wall"
        assert sim.reaction.impact_age == 0.9, "Sliding is not ground contact"
        effect = getattr(pet, "_reaction_effect", None)
        assert effect is None or not effect.isVisible()
        if sim.machine.elapsed > 1.5:
            player = pet.players[id(sim.girl)]
            assert player.name == "girl.slide_down"
            assert player.clip.loop and not player.finished
            assert sim.girl.y > previous_y, "The animated struggle must descend"
            slide_frames.add(pixels(pet.windows[id(sim.girl)]._pixmap))
            directions.add(sim.girl.facing)
            if sim.reaction.text:
                worries.add(sim.reaction.text)

    assert sim.girl.y > origin_y
    assert len(slide_frames) >= 4, "Wall sliding must visibly animate the body"
    assert directions == {facing}, "The body must face its wall while sliding"
    assert "Я соскальзываю! Держаться!" in worries
    assert pet._reaction_bubble.isVisible()
    frozen = (player.elapsed, reaction_clock(sim.reaction))
    for _ in range(20):
        pet.render(0)
    assert (player.elapsed, reaction_clock(sim.reaction)) == frozen

    falling_frames = set()
    saw_fall = False
    for _ in range(240):
        previous = sim.state
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        if sim.state == State.FALL:
            saw_fall = True
            assert sim.reaction.impact_age == 0.9
            falling_frames.add(pixels(pet.windows[id(sim.girl)]._pixmap))
        elif previous == State.FALL:
            assert sim.girl.y == sim.bounds.bottom
            assert sim.reaction.impact_age == 0
            assert sim.reaction.impact_point == (sim.girl.x, sim.girl.y)
            assert pet._reaction_effect.isVisible()
            break
    else:
        pytest.fail("The natural wall timeout must fall and reach the ground")
    assert saw_fall
    assert len(falling_frames) >= 3, "The airborne fall must visibly move"


@pytest.mark.parametrize("command", ["cling_left", "cling_right"])
@pytest.mark.parametrize("suspended", ["paused", "hidden"])
def test_wall_slide_freezes_while_paused_or_hidden_then_resumes(
    companion, command, suspended
):
    controller, pet = companion
    sim = pet.simulation
    cursor = reach_wall(pet, command)
    advance(pet, 2, cursor)
    assert sim.girl.animation == "girl.slide_down"
    player = pet.players[id(sim.girl)]
    if suspended == "paused":
        controller.paused = sim.paused = True
    else:
        controller.visible = False
    frozen = (
        sim.girl.y,
        sim.machine.elapsed,
        player.elapsed,
        reaction_clock(sim.reaction),
    )
    advance(pet, 0.5, cursor)
    assert (
        sim.girl.y,
        sim.machine.elapsed,
        player.elapsed,
        reaction_clock(sim.reaction),
    ) == frozen
    bubble = getattr(pet, "_reaction_bubble", None)
    assert bubble is None or not bubble.isVisible()
    if suspended == "paused":
        controller.paused = sim.paused = False
    else:
        controller.visible = True
    advance(pet, 0.5, cursor)
    assert sim.girl.y > frozen[0]
    assert sim.machine.elapsed > frozen[1]
    assert player.elapsed > frozen[2]


def test_stationary_mouse_hold_struggles_and_complains(companion):
    _, pet = companion
    sim = pet.simulation
    cursor = pick_up(pet)
    origin = (sim.girl.x, sim.girl.y)
    frames = set()
    for tick in range(90):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        assert sim.state == State.DRAGGED
        assert (sim.girl.x, sim.girl.y) == origin
        frames.add(pixels(pet.windows[id(sim.girl)]._pixmap))
        if tick == 19:
            assert sim.reaction.text.strip(), (
                "A held character must protest within .35 seconds"
            )
    assert len(frames) >= 3, "A stationary grip must visibly animate the body"
    assert sim.reaction.text.strip(), "The held character must protest"
    assert pet._reaction_bubble.isVisible()
    frozen = reaction_clock(sim.reaction)
    for _ in range(20):
        pet.render(0)
    assert reaction_clock(sim.reaction) == frozen


@pytest.mark.parametrize("velocity", [(0, 0), (650, -250), (-650, -250)])
def test_drop_and_throw_tumble_then_make_one_short_animated_impact(companion, velocity):
    _, pet = companion
    sim = pet.simulation
    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    sim.end_drag()
    sim.girl.vx, sim.girl.vy = velocity
    assert sim.state == State.FALL
    angles, falling_frames = set(), set()
    impact_frames = set()
    impact_started = False
    impact_ended = False
    impact_ticks = 0
    for _ in range(360):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        if sim.state == State.FALL:
            angles.add(round(sim.reaction.angle, 2))
            falling_frames.add(pixels(pet.windows[id(sim.girl)]._pixmap))
        active = 0 <= sim.reaction.impact_age < 0.9
        if active:
            assert not impact_ended, "One ground contact must not restart the cloud"
            impact_started = True
            impact_ticks += 1
            assert sim.reaction.impact_point is not None
            assert pet._reaction_effect.isVisible()
            impact_frames.add(pixels(pet._reaction_effect.grab()))
            frozen = reaction_clock(sim.reaction)
            for _ in range(3):
                pet.render(0)
            assert reaction_clock(sim.reaction) == frozen
        elif impact_started:
            impact_ended = True
            assert not pet._reaction_effect.isVisible()
            break
    assert len(angles) >= 3, "Airborne character must rotate through a tumble"
    assert len(falling_frames) >= 3, "Actual rendered falling pixels must change"
    assert impact_started and impact_ended, (
        "Ground contact must start and finish the cloud"
    )
    assert impact_ticks < 60, "The impact cloud must expire in under one second"
    assert len(impact_frames) >= 3, (
        "The cloud must animate rather than remain a static stamp"
    )
    advance(pet, 0.3, cursor)
    assert not (0 <= sim.reaction.impact_age < 0.9), (
        "Finished impact must stay finished"
    )


@pytest.mark.parametrize("suspended", ["paused", "hidden"])
def test_reaction_clocks_stop_while_paused_or_hidden(companion, suspended):
    controller, pet = companion
    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    if suspended == "paused":
        controller.paused = pet.simulation.paused = True
    else:
        controller.visible = False
    frozen = reaction_clock(pet.simulation.reaction)
    advance(pet, 0.5, cursor)
    assert reaction_clock(pet.simulation.reaction) == frozen
    assert not pet._reaction_bubble.isVisible()
    effect = getattr(pet, "_reaction_effect", None)
    assert effect is None or not effect.isVisible()


def test_companion_close_hides_reaction_windows(companion):
    _, pet = companion
    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    bubble = pet._reaction_bubble
    pet.simulation.end_drag()
    for _ in range(240):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        if 0 <= pet.simulation.reaction.impact_age < 0.9:
            break
    effect = pet._reaction_effect
    assert effect.isVisible()
    pet.close()
    assert not bubble.isVisible()
    assert not effect.isVisible()


@pytest.mark.parametrize("character", ["classic", "version2"])
def test_held_birds_use_the_characters_own_hands_and_anger_has_motion(character):
    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader(character)
    for name in [
        "girl.hold_one_pigeon",
        "girl.hold_two_pigeons",
        "girl.hold_three_pigeons",
        "girl.cuddle_pigeon",
    ]:
        assert "pigeon" in loader.clip(name).embedded_props, (
            "Holding artwork must own its birds"
        )
    for variant in ["gray", "light", "white"]:
        held = loader.clip(f"pigeon.{variant}.held")
        assert all("held" not in frame.image.lower() for frame in held.frames)
        assert all(
            "617_510" not in frame.image
            and "817_510" not in frame.image
            and "537_268" not in frame.image
            for frame in held.frames
        ), "Standalone human-hand bird artwork must not render"
    angry = loader.clip("girl.angry")
    angry_images = {
        hashlib.sha256((ROOT / "_internal" / frame.image).read_bytes()).hexdigest()
        for frame in angry.frames
    }
    assert len(angry_images) >= 4, "Anger must have distinct visible animation frames"
    if character == "version2":
        held_body = loader.clip("girl.dragged_by_cursor")
        assert (
            len(
                {
                    hashlib.sha256(
                        (ROOT / "_internal" / frame.image).read_bytes()
                    ).hexdigest()
                    for frame in held_body.frames
                }
            )
            >= 4
        )
    application.processEvents()


def test_hard_landing_plays_angry_body_then_recovers(companion):
    _, pet = companion
    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    sim = pet.simulation
    sim.end_drag()
    sim.director.remaining = 10000
    angry_pixels = set()
    states = set()
    for _ in range(420):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        states.add(sim.state)
        if pet.players[id(sim.girl)].name == "girl.angry":
            angry_pixels.add(pixels(pet.windows[id(sim.girl)]._pixmap))
    assert State.CRASH in states
    assert len(angry_pixels) >= 4, (
        "After the impact she must visibly argue, then recover"
    )
    assert sim.state == State.IDLE


def test_repeated_pickup_cancels_old_impact_and_starts_a_fresh_protest(companion):
    _, pet = companion
    sim = pet.simulation
    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    sim.end_drag()
    for _ in range(120):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        if sim.reaction.impact_age < 0.9:
            break
    assert pet._reaction_effect.isVisible()
    cursor = pick_up(pet)
    assert not pet._reaction_effect.isVisible()
    assert sim.reaction.impact_age == 0.9
    assert sim.reaction.text == ""
    advance(pet, 0.4, cursor)
    assert sim.reaction.text
    assert pet._reaction_bubble.isVisible()


@pytest.mark.parametrize("direction", [-1, 1])
def test_fast_mouse_release_between_timer_ticks_preserves_throw_momentum(
    companion, install_reactions, monkeypatch, direction
):
    _, pet = companion
    clock = [100.0]
    monkeypatch.setattr(install_reactions.time, "perf_counter", lambda: clock[0])
    cursor = pick_up(pet)
    clock[0] += 0.2
    pet.drag_to(*cursor)
    clock[0] += 0.04
    pet.drag_to(cursor[0] + direction * 50, cursor[1] - 20)
    # No simulation timer sample between the final mouse move and release.
    pet.simulation.cursor.velocity = (0, 0)
    clock[0] += 0.005
    pet.simulation.end_drag()
    assert pet.simulation.state == State.FALL
    assert pet.simulation.girl.vx * direction > 200
    assert pet.simulation.reaction.spin * direction > 300


def test_protest_voice_respects_mute_and_does_not_repeat_on_redraw(
    companion, install_reactions, monkeypatch
):
    _, pet = companion

    class Voice:
        def __init__(self, *args):
            self.lines = []
            self.stopped = 0

        def availableVoices(self):
            return []

        def setVolume(self, value):
            self.volume = value

        def setRate(self, value):
            self.rate = value

        def say(self, text):
            self.lines.append(text)

        def stop(self):
            self.stopped += 1

        def deleteLater(self):
            pass

    monkeypatch.setattr(install_reactions, "QTextToSpeech", Voice)
    pet.config.speech_enabled = True
    pet.config.mute = False
    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    voice = pet._reaction_voice
    assert len(voice.lines) == 1 and voice.lines[0] == pet.simulation.reaction.text
    for _ in range(20):
        pet.render(0)
    assert len(voice.lines) == 1
    pet.config.mute = True
    advance(pet, 0.1, cursor)
    assert voice.stopped > 0


def test_telegram_message_stays_intact_through_physical_reaction(companion):
    _, pet = companion
    from app.messages import IncomingMessage

    cursor = pick_up(pet)
    advance(pet, 0.4, cursor)
    message = IncomingMessage(123, "Проверка очереди", 42)
    assert pet.speech.enqueue(message)
    advance(pet, 0.6, cursor)
    if pet.config.character == 'version2':
        assert pet.speech.current == message
        assert not pet.speech._queue
    else:
        assert pet.speech.current is None
        assert list(pet.speech._queue) == [message]
    pet.simulation.end_drag()
    pet.simulation.director.remaining = 10000
    advance(pet, 6, cursor)
    assert pet.speech.current == message or not pet.speech._queue
