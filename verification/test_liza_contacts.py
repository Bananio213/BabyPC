"""Authored hands meet the core attachment while feet keep normal physics."""

import json
from pathlib import Path

import pytest

from test_liza_runtime import liza_scene as liza_scene, liza_runtime as liza_runtime, scene as scene
from test_mouse_hold import State


def test_hand_landmarks_meet_cursor_and_upper_edge_in_both_directions(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    data = json.loads(Path(pet.loader.manifest_path).read_text(encoding="utf-8"))
    for state in (State.CAUGHT_CURSOR, State.HANG):
        for name in ("girl.hang_two_hands", "girl.hang_one_hand", "girl.swing_left", "girl.spin_on_cursor"):
            for facing in (-1, 1):
                sim._set(state, 1000)
                sim.girl.facing, sim.girl.animation = facing, name
                offset = sim.geometry.height * (.8 if state == State.CAUGHT_CURSOR else 1)
                target_y = 100 if state == State.CAUGHT_CURSOR else sim.bounds.top
                sim.girl.x, sim.girl.y = 400, target_y + offset
                for _ in range(4):
                    pet.render(.05)
                    player = pet.players[id(sim.girl)]
                    resolved = name
                    while resolved in pet.loader.aliases:
                        resolved = pet.loader.aliases[resolved]
                    x, y = data["interaction_contacts"][resolved][player.index]
                    if facing < 0:
                        x = 256 - x
                    window = pet.windows[id(sim.girl)]
                    assert window.x() + x * pet.config.scale == pytest.approx(400, abs=1)
                    assert window.y() + y * pet.config.scale == pytest.approx(target_y, abs=1)


def test_leaving_hand_attachment_keeps_the_visible_origin(liza_scene, monkeypatch):
    _, pet = liza_scene
    sim = pet.simulation
    sim._set(State.CAUGHT_CURSOR, 1000)
    sim.cursor.position = (400, 100)
    sim.girl.x, sim.girl.y = 400, 100 + sim.geometry.height * .8
    sim.girl.animation = "girl.hang_one_hand"
    pet.render(0)
    window = pet.windows[id(sim.girl)]
    origin = window.x(), window.y()
    # Native timeout changes the state during update; avoid spending a physics
    # step so this assertion measures anchor handoff alone.
    monkeypatch.setattr(sim, "_step", lambda dt: sim._set(State.FALL))
    sim.update(.02, sim.cursor.position)
    sim.girl.animation = "girl.fall_loop"
    pet.render(0)
    assert (window.x(), window.y()) == pytest.approx(origin, abs=1)


def test_idle_cannot_interrupt_the_physical_hang_or_move_its_contact(liza_scene):
    _, pet = liza_scene
    sim = pet.simulation
    sim._set(State.HANG, 1000)
    sim.girl.x, sim.girl.y = 400, sim.bounds.top + sim.geometry.height
    sim.girl.animation = "girl.hang_two_hands"
    pet.render(0)
    window = pet.windows[id(sim.girl)]
    origin = window.x(), window.y()
    assert not pet.command("idle")
    pet.render(0)
    assert sim.state == State.HANG
    assert (window.x(), window.y()) == pytest.approx(origin, abs=1)
