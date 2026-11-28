"""Full broom poses and their actual scene playback in the shipped runtime."""

import hashlib

from PIL import Image
import pytest
from PySide6.QtGui import QImage

from test_movement import assert_continuous_step, prepare, step
from test_reactions import (
    CharacterLoader,
    QApplication,
    ROOT,
    companion as companion,
    install_reactions as install_reactions,
    pixels,
)


SWINGS = tuple(f"girl.broom_swing_{index}" for index in (1, 2, 3))


def alpha_bounds(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    rgba = Image.frombytes("RGBA", (image.width(), image.height()),
                           image.bits().tobytes())
    return rgba.getchannel("A").getbbox()


@pytest.mark.parametrize("character", ["classic", "version2"])
@pytest.mark.parametrize("name", SWINGS)
def test_broom_swings_have_multiple_complete_articulated_frames(character, name):
    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader(character)
    clip = loader.clip(name)
    assert "broom" in clip.embedded_props
    assert len({hashlib.sha256((ROOT / "_internal" / frame.image).read_bytes()).hexdigest()
                for frame in clip.frames}) >= 3, (
        "Each stroke needs distinct arm/body/broom poses, not one held stamp"
    )
    for scale in (0.7, 1, 1.6):
        for facing in (-1, 1):
            for index in range(len(clip.frames)):
                frame = loader.frame(name, index=index, scale=scale, facing=facing)
                bounds = alpha_bounds(frame)
                assert bounds is not None
                left, top, right, bottom = bounds
                assert 0 < left < right < frame.width(), (
                    f"{character}/{name}/{index}: full broom and hair need side gutters"
                )
                assert 0 < top < bottom < frame.height(), (
                    f"{character}/{name}/{index}: feet and broom must not hit a cell edge"
                )
    application.processEvents()


def begin_scene(pet, command):
    sim = prepare(pet)
    if command == "guards":
        # Broom ownership is a normal prerequisite for defense in the runtime.
        sim.has_broom = True
    origin = sim.girl.x, sim.girl.y
    assert sim.command(command)
    assert (sim.girl.x, sim.girl.y) == origin
    return sim


@pytest.mark.parametrize("command", ["broom", "guards"])
def test_actual_broom_and_guard_defense_play_full_motion_and_finish(companion, command):
    _, pet = companion
    sim = begin_scene(pet, command)
    frames = {name: set() for name in SWINGS}
    scene_finished = False
    for _ in range(60 * 30):
        previous = sim.girl.x, sim.girl.y, sim.girl.vy
        actor_positions = {id(actor): (actor.x, actor.y) for actor in sim.actors}
        step(pet)
        assert_continuous_step(sim, previous)
        for actor in sim.actors:
            if actor.kind != "prop" and id(actor) in actor_positions:
                old_x, old_y = actor_positions[id(actor)]
                allowed = sim.config.pet_speed * 2 / 60 + 0.01
                assert abs(actor.x - old_x) <= allowed
                assert abs(actor.y - old_y) <= allowed
        player = pet.players[id(sim.girl)]
        if player.name in SWINGS:
            body = pet.windows[id(sim.girl)]._pixmap
            frames[player.name].add(pixels(body))
            assert "broom" in player.clip.embedded_props
            for actor in sim.actors:
                if actor.kind == "prop" and actor.animation == "prop.broom":
                    window = pet.windows.get(id(actor))
                    assert window is None or not window.isVisible(), (
                        "The broom in her hands must not acquire a second detached window"
                    )
        if sim.scene is None and sim.reaction.motion is None:
            scene_finished = True
            break
    assert scene_finished, "Sweeping/defense must finish rather than remain stuck"
    assert all(len(found) >= 3 for found in frames.values()), frames
    assert len(set().union(*frames.values())) >= 8, (
        "Playback must actually reach the distinct swing frames"
    )
    assert sim.girl.animation not in SWINGS
    assert not sim._scene_actors
    for name in ("_reaction_effect", "_broom_effect"):
        effect = getattr(pet, name, None)
        assert effect is None or not effect.isVisible()


@pytest.mark.parametrize("command", ["broom", "guards"])
@pytest.mark.parametrize("suspended", ["paused", "hidden"])
def test_broom_redraw_and_suspension_preserve_playback(companion, command, suspended):
    controller, pet = companion
    sim = begin_scene(pet, command)
    for _ in range(60 * 8):
        step(pet)
        if pet.players[id(sim.girl)].name in SWINGS:
            break
    else:
        pytest.fail("The scene must reach a broom stroke")
    for _ in range(6):
        step(pet)
    player = pet.players[id(sim.girl)]
    assert player.name in SWINGS

    def snapshot():
        return (sim.girl.x, sim.girl.y, sim.scene["age"], player.name,
                player.elapsed, pixels(pet.windows[id(sim.girl)]._pixmap))

    frozen = snapshot()
    for _ in range(20):
        pet.render(0)
    assert snapshot() == frozen, "Redraw must not rewind or advance the stroke"
    if suspended == "paused":
        controller.paused = sim.paused = True
    else:
        controller.visible = False
    for _ in range(30):
        step(pet)
    assert snapshot() == frozen
    if suspended == "paused":
        controller.paused = sim.paused = False
    else:
        controller.visible = True
    for _ in range(12):
        step(pet)
    assert sim.scene["age"] > frozen[2]


@pytest.mark.parametrize("scale", [0.7, 1, 1.6])
def test_larger_broom_canvas_keeps_physical_feet_anchor(companion, scale):
    _, pet = companion
    pet.config.scale = scale
    sim = begin_scene(pet, "broom")
    for _ in range(60 * 8):
        step(pet)
        player = pet.players[id(sim.girl)]
        if player.name in SWINGS:
            break
    else:
        pytest.fail("The scene must reach a broom stroke")
    window = pet.windows[id(sim.girl)]
    # Windows historically assume anchor == bottom. A taller art canvas must
    # compensate at display time without changing the physics actor itself.
    anchor_x, anchor_y = player.clip.anchor
    canvas_width, canvas_height = player.clip.canvas
    assert window.width() == round(canvas_width * scale)
    assert window.height() == round(canvas_height * scale)
    assert window.x() + round(anchor_x * scale) == pytest.approx(sim.girl.x, abs=1)
    assert window.y() + round(anchor_y * scale) == pytest.approx(sim.girl.y, abs=1)


def test_broom_dust_moves_without_redraw_clock_or_clipped_edges(companion):
    controller, pet = companion
    begin_scene(pet, "broom")
    for _ in range(180):
        step(pet)
        if getattr(pet, "_broom_effect", None) is not None:
            break
    effect = pet._broom_effect
    frames = set()
    for _ in range(20):
        step(pet)
        assert effect.isVisible()
        pixmap = effect._pixmap
        left, top, right, bottom = alpha_bounds(pixmap)
        assert 0 < left < right < pixmap.width()
        assert 0 < top < bottom < pixmap.height()
        frames.add(pixels(pixmap))
    assert len(frames) >= 8
    frozen = pixels(effect._pixmap)
    for _ in range(10):
        pet.render(0)
    assert pixels(effect._pixmap) == frozen
    controller.paused = pet.simulation.paused = True
    step(pet)
    assert not effect.isVisible()
    assert pixels(effect._pixmap) == frozen
    pet.close()
    assert not effect.isVisible()
