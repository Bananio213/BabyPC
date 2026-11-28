"""Liza's raster motions must not move the native window or restart its clock."""

import pytest
from PySide6.QtGui import QImage

from test_liza_runtime import liza_runtime as liza_runtime, liza_scene as liza_scene
from test_mouse_hold import ROOT
from test_screen_runtime import scene as scene, step


ACTIONS = [(None, 4.4), ("liza_turn", 1.2), ("liza_hands", 1.8),
           ("liza_hop", 1.6), ("liza_sit", 11.2)]


@pytest.fixture
def presentation(liza_scene):
    from app.animation_clock import install

    install()
    _, pet = liza_scene
    return pet


@pytest.mark.parametrize("facing", [-1, 1])
@pytest.mark.parametrize("action,seconds", ACTIONS)
def test_authored_motion_preserves_world_contact_and_native_window(presentation, facing,
                                                                 action, seconds):
    pet = presentation
    sim = pet.simulation
    sim.girl.facing = facing
    step(pet, .04)
    origin = sim.girl.x, sim.girl.y
    window = pet.windows[id(sim.girl)]
    geometry = window.geometry()
    player = pet.players[id(sim.girl)]
    if action:
        assert sim.command(action)
    previous_name, previous_elapsed = player.name, player.elapsed
    seen = set()
    for _ in range(round(seconds / .04)):
        step(pet, .04)
        assert (sim.girl.x, sim.girl.y) == origin
        assert window.geometry() == geometry
        assert pet.players[id(sim.girl)] is player
        if player.name == previous_name:
            assert player.elapsed >= previous_elapsed
        previous_name, previous_elapsed = player.name, player.elapsed
        seen.add((player.name, player.index))
        anchor = player.clip.anchor
        assert window.x() + anchor[0] * pet.config.scale == pytest.approx(origin[0], abs=1)
        assert window.y() + anchor[1] * pet.config.scale == pytest.approx(origin[1], abs=1)
    assert len(seen) > 2
    if action == "liza_sit":
        assert any(name.startswith("girl.stand_") for name, _ in seen)


@pytest.mark.parametrize("action", [None, "liza_turn", "liza_hands", "liza_hop", "liza_sit"])
def test_zero_redraw_keeps_original_frame_alpha_and_animation_phase(presentation, action):
    pet = presentation
    sim = pet.simulation
    if action:
        assert sim.command(action)
    step(pet, .04)
    player = pet.players[id(sim.girl)]
    window = pet.windows[id(sim.girl)]
    before = player.name, player.index, player.elapsed, window.geometry()
    pixels = window._pixmap.toImage()
    source = QImage(str(ROOT / "characters/liza" / player.clip.frames[player.index].image))
    assert not source.isNull() and source.hasAlphaChannel()
    # Qt composites premultiplied colors; compare in that representation so
    # translucent edge rounding is not mistaken for a changed drawing.
    premultiplied = QImage.Format.Format_ARGB32_Premultiplied
    # A displayed instant may lie between authored keyframes. It must match
    # the player's interpolation at that phase, retaining premultiplied alpha.
    expected = player.pixmap(scale=pet.config.scale, facing=sim.girl.facing).toImage()
    assert pixels.convertToFormat(premultiplied) == expected.convertToFormat(premultiplied)
    for _ in range(5):
        pet.render(0)
        assert (player.name, player.index, player.elapsed, window.geometry()) == before
        assert window._pixmap.toImage() == pixels
