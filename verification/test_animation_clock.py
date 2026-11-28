"""Animation time follows accepted ticks, independently of presentation count."""

import importlib.util
import math
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_mouse_hold import CharacterLoader, Config, PetController, QApplication, ROOT, State
from test_profiles import load_profile_runtime
from test_reactions import install_reactions as install_reactions
from test_liza_runtime import liza_runtime as liza_runtime


LOOKS = [("classic", "default"), ("version2", "default"),
         ("version2", "outfit_03"), ("version2", "outfit_04")]


@pytest.fixture(scope="module")
def clock_runtime(install_reactions, liza_runtime):
    # Match the executable: screen/Liza wrappers must precede the final clock.
    load_profile_runtime()
    name = "app.animation_clock"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / "app/animation_clock.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    module = sys.modules[name]
    module.install()
    return module


@pytest.fixture
def held_pet(clock_runtime, request):
    character, preset, scale = request.param
    application = QApplication.instance() or QApplication([])
    controller = PetController(Config(character=character, character_preset=preset,
                                      scale=scale, speech_enabled=False),
                               tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    pet = controller.companions[0]
    girl = pet.simulation.girl
    cursor = girl.x, girl.y - 60 * scale
    pet.begin_drag(*cursor)
    pet.render(0)
    try:
        yield controller, pet, cursor
    finally:
        controller.quit()
        application.processEvents()


@pytest.mark.parametrize("held_pet", [(character, preset, scale)
                                     for character, preset in LOOKS
                                     for scale in (.75, 1, 1.3)], indirect=True)
def test_positive_redraws_cannot_advance_an_animation_twice(held_pet):
    _, pet, cursor = held_pet
    player = pet.players[id(pet.simulation.girl)]
    start = player.elapsed
    for _ in range(24):
        pet.tick(1 / 60, cursor)
        for _ in range(4):
            pet.render(1 / 60)
    assert player.elapsed - start == pytest.approx(.4)


@pytest.mark.parametrize("held_pet", [(character, preset, 1)
                                     for character, preset in LOOKS], indirect=True)
def test_ticks_accumulate_when_presentation_is_batched(held_pet):
    _, pet, cursor = held_pet
    player = pet.players[id(pet.simulation.girl)]
    start = player.elapsed
    for _ in range(24):
        pet.tick(1 / 60, cursor)
    pet.render(1 / 60)
    assert player.elapsed - start == pytest.approx(.4)


@pytest.mark.parametrize("held_pet", [("classic", "default", 1),
                                     ("version2", "outfit_04", 1),
                                     ("liza", "default", 1)], indirect=True)
def test_interaction_clock_does_not_rescan_character_packages(held_pet, monkeypatch):
    import app.character_profiles as profiles

    _, pet, cursor = held_pet
    player = pet.players[id(pet.simulation.girl)]
    before = player.elapsed

    def unexpected_discovery(*args, **kwargs):
        raise AssertionError("A frame must not rediscover and stat character resources")

    monkeypatch.setattr(profiles, "discover_characters", unexpected_discovery)
    pet.drag_to(*cursor)
    pet.tick(.05, cursor)
    pet.render(.05)
    assert player.elapsed - before == pytest.approx(.05)


@pytest.mark.parametrize("held_pet", [("version2", "outfit_04", 1)], indirect=True)
def test_zero_redraw_preserves_pending_tick_and_install_is_idempotent(held_pet, clock_runtime):
    from app.companion import Companion

    _, pet, cursor = held_pet
    player = pet.players[id(pet.simulation.girl)]
    pet.tick(.05, cursor)
    before = player.elapsed
    for _ in range(10):
        pet.render(0)
    assert player.elapsed == before
    pet.render(.05)
    assert player.elapsed - before == pytest.approx(.05)
    tick, render = Companion.tick, Companion.render
    clock_runtime.install()
    assert (Companion.tick, Companion.render) == (tick, render)


@pytest.mark.parametrize("held_pet", [("version2", "outfit_04", 1)], indirect=True)
@pytest.mark.parametrize("dormant", ["paused", "hidden", "disabled", "closed"])
def test_dormant_companion_cannot_bank_animation_time(held_pet, dormant, monkeypatch):
    controller, pet, cursor = held_pet
    player = pet.players[id(pet.simulation.girl)]
    pet.tick(.05, cursor)
    before = player.elapsed
    if dormant == "paused":
        monkeypatch.setattr(controller, "paused", True)
    elif dormant == "hidden":
        monkeypatch.setattr(controller, "visible", False)
    elif dormant == "closed":
        monkeypatch.setattr(controller, "_closed", True)
    else:
        entry = controller.config.character_profiles[pet.config.character]
        monkeypatch.setitem(entry, "enabled", False)
    for _ in range(4):
        pet.tick(.1, cursor)
        pet.render(.1)
    assert player.elapsed == before
    monkeypatch.undo()
    pet.tick(.05, cursor)
    pet.render(.05)
    assert player.elapsed - before == pytest.approx(.05)


@pytest.mark.parametrize("held_pet", [("classic", "default", 1)], indirect=True)
def test_tick_budget_uses_the_physics_delta_bound(held_pet):
    _, pet, cursor = held_pet
    player = pet.players[id(pet.simulation.girl)]
    before = player.elapsed
    pet.tick(2, cursor)
    pet.render(2)
    assert player.elapsed - before == pytest.approx(.1)
    for value in (0, -.1, math.inf, math.nan):
        pet.tick(value, cursor)
        pet.render(value)
    assert player.elapsed - before == pytest.approx(.1)


@pytest.mark.parametrize("held_pet", [(character, preset, 1)
                                     for character, preset in LOOKS], indirect=True)
def test_message_animation_advances_while_speech_blocks_physics(held_pet):
    from app.messages import IncomingMessage

    _, pet, cursor = held_pet
    sim = pet.simulation
    sim.reaction.motion = None
    sim._set(State.IDLE, 100)
    sim.girl.y, sim.girl.vy = sim.bounds.bottom, 0
    pet.speech.current = IncomingMessage(1, "Clock regression")
    pet.render(0)
    before = sim.elapsed
    interval = min(.05, pet.loader.clip("girl.talk_start").duration / 4)
    pet.tick(interval, cursor)
    for _ in range(4):
        pet.render(interval)
    assert sim.elapsed == before, "The presenter intentionally owns this grounded pose"
    assert pet.pose.elapsed == pytest.approx(interval)
    assert pet._message_player.elapsed == pytest.approx(interval)


@pytest.mark.parametrize("character,preset", LOOKS + [("liza", "default")])
def test_every_installed_clip_respects_declared_frame_durations(clock_runtime, character, preset):
    from app.animation import AnimationPlayer

    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader(character, preset)
    for name in loader.clips.keys() | loader.aliases.keys():
        clip = loader.clip(name)
        assert clip.frames and all(math.isfinite(value) and value > 0
                                   for value in clip.frame_durations), name
        player = AnimationPlayer(loader, name)
        for index, duration in enumerate(clip.frame_durations):
            player.update(duration / 2)
            assert player.index == index, name
            elapsed = player.elapsed
            player.play(name)
            assert player.elapsed == elapsed, name
            player.update(duration / 2)
            expected = index + 1 if index + 1 < len(clip.frames) else (0 if clip.loop else index)
            assert player.index == expected, name
        assert player.finished is not clip.loop, name
        assert player.elapsed == pytest.approx(clip.duration), name
        player.update(clip.duration)
        assert player.elapsed == pytest.approx(clip.duration * (2 if clip.loop else 1)), name
    application.processEvents()


def test_once_loop_switch_preserves_remainder_and_frame_event_order(clock_runtime):
    from app.animation import AnimationPlayer

    source = CharacterLoader("classic").clip("girl.idle_front")
    frame = source.frames[0]
    loop = replace(source, name="loop", frames=tuple(replace(frame, duration_ms=duration,
                                                            event=f"loop-{index}" if index else None)
                                                   for index, duration in enumerate((100, 200, 300))))
    once = replace(source, name="once", loop=False,
                   frames=(replace(frame, duration_ms=150, event=None),
                           replace(frame, duration_ms=250, event="once-1")))
    clips = {"loop": loop, "alias": loop, "once": once}
    events, completed = [], []
    player = AnimationPlayer(SimpleNamespace(clip=clips.__getitem__), "loop",
                             on_frame_event=events.append, on_finished=completed.append)
    player.update(.05)
    player.request("alias")
    assert player.elapsed == .05 and player.name == "alias"
    player.request("once")
    player.update(.7)
    assert player.name == "once" and player.elapsed == pytest.approx(.15)
    assert player.index == 1 and events == ["loop-1", "loop-2", "once-1"]
    player.update(.25)
    assert player.finished and completed == ["once"]
    player.update(1)
    assert completed == ["once"] and player.elapsed == pytest.approx(.4)
